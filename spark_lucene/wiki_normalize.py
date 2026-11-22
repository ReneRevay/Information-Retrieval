from pyspark.sql import Column, functions as F

LIST_SEPARATOR = "; "
LIST_TEMPLATES = (
    r"(?:unbulleted[ _]list|ubl|hlist|flatlist|flat[ _]list|plainlist|plain[ _]list|nowrap"
    r"|cslist|collapsible[ _]list|vgrelease|video[ _]game[ _]release)"
)
FOOTNOTE_TEMPLATES = r"(?:efn|sfn|refn|ref|cite[^|}]*|citation needed|cn)"
XML_ENTITIES = [("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&nbsp;", " "), ("&amp;", "&")]

def normalize_wiki(col: Column) -> Column:
    c = col

    # 1. XML entities from the dump -> real characters
    for entity, char in XML_ENTITIES:
        c = F.regexp_replace(c, entity, char)

    # 2. HTML comments  <!-- ... -->
    c = F.regexp_replace(c, r"(?s)<!--.*?-->", "")

    # 3. references  <ref>...</ref>  and  <ref name="x" />
    c = F.regexp_replace(c, r"(?is)<ref[^>]*/>|<ref[^>]*>.*?</ref>", "")

    # 4. footnote templates  {{efn|...}}  {{cite web|...}}
    c = F.regexp_replace(c, r"(?i)\{\{\s*" + FOOTNOTE_TEMPLATES + r"\s*(?:\|[^{}]*)?\}\}", "")

    # 5. links  [[Target|Shown]] -> Shown,  [[Target]] -> Target
    c = F.regexp_replace(c, r"\[\[(?:[^\]|]*\|)?([^\]|]*)\]\]", "$1")

    # named template parameters  {{Collapsible list|title=...|a|b}} -> {{Collapsible list|a|b}}
    c = F.regexp_replace(c, r"\|\s*\w+\s*=[^|{}]*", "")

    # 6.+7. done twice, so a template inside a template is handled too:
    #   {{Collapsible list|{{nowrap|a}}|b}} -> {{Collapsible list|a|b}} -> a|b
    for _ in range(2):
        # 6. list templates  {{ubl|a|b|c}} -> a|b|c  (the "|" become separators in step 8)
        c = F.regexp_replace(c, r"(?i)\{\{\s*" + LIST_TEMPLATES + r"\s*\|([^{}]*)\}\}", "$1")
        # 7. any other (non-list) template  {{small|(consoles)}} -> removed
        c = F.regexp_replace(c, r"(?i)\{\{(?!\s*" + LIST_TEMPLATES + r"\s*\|)[^{}]*\}\}", "")

    # a template that is never closed on this line, e.g. "{{Plainlist" whose
    # items are on the next lines (only the first line is captured) -> removed
    c = F.regexp_replace(c, r"\{\{[^}]*$", "")

    # 8. list separators: remaining "|", <br>, <br />, and "*" bullets
    c = F.regexp_replace(c, r"\|", LIST_SEPARATOR)
    c = F.regexp_replace(c, r"(?i)<br\s*/?>", LIST_SEPARATOR)
    c = F.regexp_replace(c, r"(?:^|\s)\*\s*", LIST_SEPARATOR)

    # 9. leftover HTML tags  <small>, </span>, ...
    c = F.regexp_replace(c, r"<[^>]*>", "")

    # 10. bold / italic markup  '''bold'''  ''italic''
    c = F.regexp_replace(c, r"'{2,}", "")

    # 11. tidy up: single spaces, one separator between items, none at the ends
    c = F.regexp_replace(c, r"\s+", " ")
    c = F.regexp_replace(c, r"(?:\s*;\s*)+", LIST_SEPARATOR)
    c = F.regexp_replace(c, r"^[\s;]+|[\s;]+$", "")
    return c


# Inline templates whose (first) argument is visible text in the article:
#   {{vgy|1999}} -> 1999,  {{nowrap|Final Fantasy}} -> Final Fantasy,  {{nihongo|Bubble Bobble|...}} -> Bubble Bobble
TEXT_TEMPLATES = r"(?:vgy|nowrap|small|sic|nihongo|keypress|abbr|lang\|[a-z-]+)"
# Entities that wiki authors write themselves (they become visible after &amp; is decoded)
WIKI_ENTITIES = [("&nbsp;", " "), ("&ndash;", "-"), ("&mdash;", "-"), ("&hellip;", "..."), ("&times;", "x")]


def normalize_text(col: Column) -> Column:
    """Turn a whole wiki section (prose, several paragraphs) into plain one-line text.

    Unlike normalize_wiki() nothing is turned into "; " list separators:
    the result reads like normal sentences.
    """
    c = col

    # 1. XML entities from the dump (&amp; last), then the wiki's own entities
    for entity, char in [("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&amp;", "&")] + WIKI_ENTITIES:
        c = F.regexp_replace(c, entity, char)

    # 2. comments and references (with everything inside them)
    c = F.regexp_replace(c, r"(?s)<!--.*?-->", "")
    c = F.regexp_replace(c, r"(?is)<ref[^>]*/>|<ref[^>]*>.*?</ref>", "")

    # 3. images  [[File:x.png|thumb|caption with [[links]]]]  -> removed (also the caption)
    c = F.regexp_replace(c, r"(?i)\[\[\s*(?:File|Image):[^\[\]]*(?:\[\[[^\]]*\]\][^\[\]]*)*\]\]", "")

    # 4. tables  {| ... |}  -> removed
    c = F.regexp_replace(c, r"(?s)\{\|.*?\|\}", "")

    # 5. templates: keep the visible text of inline ones, remove all others
    #    (three rounds, so templates inside templates are removed too)
    c = F.regexp_replace(c, r"(?i)\{\{\s*" + TEXT_TEMPLATES + r"\s*\|([^{}|]*)[^{}]*\}\}", "$1")
    for _ in range(3):
        c = F.regexp_replace(c, r"\{\{[^{}]*\}\}", "")

    # 6. links  [[Target|Shown]] -> Shown,  [[Target]] -> Target,
    #    external  [https://x.com Shown] -> Shown,  [https://x.com] -> removed
    c = F.regexp_replace(c, r"\[\[(?:[^\]|]*\|)?([^\]|]*)\]\]", "$1")
    c = F.regexp_replace(c, r"\[https?://[^\s\]]+\s+([^\]]*)\]", "$1")
    c = F.regexp_replace(c, r"\[https?://[^\]]*\]", "")

    # 7. subheadings  === Setting ===  -> removed
    c = F.regexp_replace(c, r"(?m)^\s*={2,}[^=\n]*={2,}\s*$", "")

    # 8. list bullets / indentation at the start of a line  "* item", "# item", ": text"
    c = F.regexp_replace(c, r"(?m)^[*#:;]+\s*", "")

    # 9. leftover HTML tags  <br>, <small>, </span>, ...  -> a space
    c = F.regexp_replace(c, r"<[^>]*>", " ")

    # 10. bold / italic markup  '''bold'''  ''italic''
    c = F.regexp_replace(c, r"'{2,}", "")

    # 11. tidy up: one line, single spaces, no space before punctuation, no empty brackets
    c = F.regexp_replace(c, r"(?U)\s+", " ")
    c = F.regexp_replace(c, r"\s+([,.;:!?)])", "$1")
    c = F.regexp_replace(c, r"\(\s*[,;]?\s*\)", "")
    c = F.regexp_replace(c, r"\s{2,}", " ")
    return F.trim(c)
