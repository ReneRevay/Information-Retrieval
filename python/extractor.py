import os
import re
import csv
import json

from crawler import OUTPUT_DIR, read_lines


HTML_DIR = os.path.join(OUTPUT_DIR, "raw_html")
EXTRACTED_DATA = os.path.join(OUTPUT_DIR, "extracted.tsv")
EXTRACTED_LIST = os.path.join(OUTPUT_DIR, "extracted_list.txt")

GAME_LINK_REGEX = re.compile(r"https___store\.steampowered\.com_app_(\d+)_\.html")

TITLE_EXTRACT_RE = re.compile(r"<b>Title:<\/b>\s*(.*?)<br>")
RELEASE_DATE_RE = re.compile(r"<b>Release Date:</b>\s*(\b[\w\s,]+\b)")

GENRE_BLOCK_RE = re.compile(r"(?s)<b>Genre:</b>.*?</span>")
GENRE_ITEM_RE = re.compile(r'genre/[^"]*">([^<]+)</a>')

DEVELOPER_BLOCK_RE = re.compile(r"(?s)<b>Developer:</b>.*?</div>")
PUBLISHER_BLOCK_RE = re.compile(r"(?s)<b>Publisher:</b>.*?</div>")
DEVELOPER_ITEM_RE = re.compile(r">(.*?)<\/a>")
PUBLISHER_ITEM_RE = re.compile(r">(.*?)<\/a>")

PRICE_RE = re.compile(r'<meta itemprop="price" content="(\d+,\d+)">')
TAG_RE = re.compile(r"InitAppTagModal\(\s*\d+\s*,\s*(\[.*?\])\s*,")

ABOUT_SECTION_RE = re.compile(
    r"(?s)<div id=\"game_area_description\" class=\"game_area_description\">(.*?)</div>"
)
SHORT_DESCRIPTION_RE = re.compile(
    r"(?s)<div class=\"game_description_snippet\">(.*?)</div>"
)

REVIEWS_RE = re.compile(r'game_review_summary\s?(\w+)"')
MINIMUM_REQUIREMENTS_RE = re.compile(
    r"(?s)<div class=\"game_area_sys_req[^\"]*\"\s+data-os=\"([^\"]+)\">"
    r"(.*?)"
    r"(?:<strong>Recommended:</strong>|<div style=\"clear: both;\"></div>)"
)
MORE_LIKE_THIS = re.compile(r"(?s)&quot;More like this&quot;.*?(\[[\d,\s]*\])")

AGE_GATE_RE = re.compile(r'<div class="age_gate">')

HTML_TAG_RE = re.compile(r"<[^>]+>")
WHITESPACE_RE = re.compile(r"\s+")

TSV_FIELDS = [
    "app_id",
    "title",
    "release_date",
    "price",
    "reviews",
    "publishers",
    "developers",
    "genres",
    "tags",
    "more_like_this",
    "minimum_requirements",
    "short_description",
]


def clean_text(text):
    return WHITESPACE_RE.sub(" ", text).strip()


def html_to_text(html):
    text = HTML_TAG_RE.sub(" ", html)
    return clean_text(text)


def find_first(pattern, html, default=""):
    match = pattern.search(html)
    return match.group(1).strip() if match else default


def find_all_first_groups(pattern, html):
    return [match.group(1).strip() for match in pattern.finditer(html)]


def extract_from_block(block_pattern, item_pattern, html):
    block_match = block_pattern.search(html)
    if not block_match:
        return []

    return find_all_first_groups(item_pattern, block_match.group(0))


def extract_tags(html):
    match = TAG_RE.search(html)
    if not match:
        return []

    try:
        tags = json.loads(match.group(1))
        return [tag["name"] for tag in tags]
    except (json.JSONDecodeError, KeyError, TypeError):
        return []


def join_list(values):
    return "|".join(str(value) for value in values)


def extract_game_data(html):
    about_match = ABOUT_SECTION_RE.search(html)
    short_description_match = SHORT_DESCRIPTION_RE.search(html)

    more_like_this_match = MORE_LIKE_THIS.search(html)
    more_like_this = []

    minimum_requirements = {
        match.group(1): html_to_text(match.group(2))
        for match in MINIMUM_REQUIREMENTS_RE.finditer(html)
    }

    if more_like_this_match:
        try:
            more_like_this = json.loads(more_like_this_match.group(1))
        except json.JSONDecodeError:
            more_like_this = []

    return {
        "app_id": "",
        "title": find_first(TITLE_EXTRACT_RE, html),
        "release_date": find_first(RELEASE_DATE_RE, html),
        "genres": join_list(
            extract_from_block(GENRE_BLOCK_RE, GENRE_ITEM_RE, html)
        ),
        "developers": join_list(
            extract_from_block(DEVELOPER_BLOCK_RE, DEVELOPER_ITEM_RE, html)
        ),
        "publishers": join_list(
            extract_from_block(PUBLISHER_BLOCK_RE, PUBLISHER_ITEM_RE, html)
        ),
        "price": find_first(PRICE_RE, html),
        "tags": join_list(extract_tags(html)),
        "about": html_to_text(about_match.group(1)) if about_match else "",
        "short_description": (
            html_to_text(short_description_match.group(1))
            if short_description_match
            else ""
        ),
        "reviews": find_first(REVIEWS_RE, html),
        "minimum_requirements": join_list(
            f"{platform}: {text}"
            for platform, text in minimum_requirements.items()
        ),
        "more_like_this": join_list(more_like_this),
    }


def get_existing_app_ids():
    existing_app_ids = set()

    if not os.path.exists(EXTRACTED_DATA):
        return existing_app_ids

    with open(EXTRACTED_DATA, encoding="utf-8", newline="") as extracted_data:
        reader = csv.DictReader(extracted_data, delimiter="\t")

        for row in reader:
            if row.get("app_id"):
                existing_app_ids.add(row["app_id"])

    return existing_app_ids


def get_files_to_extract():
    if not os.path.exists(HTML_DIR):
        print(
            "Directory containing crawled HTML files does not exist "
            "or has been renamed."
        )
        return []

    already_extracted = set(read_lines(EXTRACTED_LIST))

    all_game_html_files = [
        file_name
        for file_name in os.listdir(HTML_DIR)
        if GAME_LINK_REGEX.match(file_name)
    ]

    not_extracted = [
        file_name
        for file_name in all_game_html_files
        if file_name not in already_extracted
    ]

    return not_extracted


def main():
    files_to_extract = get_files_to_extract()

    if not files_to_extract:
        print("No new HTML files to extract.")
        return

    existing_app_ids = get_existing_app_ids()

    with open(
        EXTRACTED_DATA,
        "a",
        encoding="utf-8",
        newline="",
    ) as extracted_data:
        writer = csv.DictWriter(
            extracted_data,
            fieldnames=TSV_FIELDS,
            delimiter="\t",
        )

        if not os.path.exists(EXTRACTED_DATA):
            writer.writeheader()

        processed_count = 0
        skipped_dlc = 0
        skipped_age_restricted = 0

        demo_games_count = 0

        try:
            for file_name in files_to_extract:
                match = GAME_LINK_REGEX.match(file_name)
                if not match:
                    continue

                game_id = match.group(1)
                file_path = os.path.join(HTML_DIR, file_name)

                try:
                    with open(file_path, encoding="utf-8") as game_file:
                        html = game_file.read()
                except OSError as error:
                    print(f"Could not read {file_name}: {error}")
                    continue

                if AGE_GATE_RE.search(html):
                    print(f"Skipping age-gated page: {file_name}")
                    skipped_age_restricted += 1
                    continue

                if game_id in existing_app_ids:
                    print(f"Skipping already extracted app: {game_id}")
                    continue

                data = extract_game_data(html)
                data["app_id"] = game_id

                if data["about"].startswith("About This Content"):
                    print(f"Skipping DLC")
                    skipped_dlc += 1
                    continue

                if not data["title"]:
                    print(f"Skipping some random product for steam deck, steam frame, etc.")
                    continue

                
                if data["title"].endswith("Demo"):
                    demo_games_count += 1

                del data["about"]
                writer.writerow(data)
                extracted_data.flush()
                existing_app_ids.add(game_id)

                with open(
                    EXTRACTED_LIST,
                    "a",
                    encoding="utf-8",
                ) as extracted_list:
                    extracted_list.write(file_name + "\n")

                processed_count += 1
                print(f"Extracted: {file_name} \n")

        except KeyboardInterrupt:
            print("\nStopped.")

    print(f"Finished. Newly extracted {processed_count} game(s) \nSkipped DLC's: {skipped_dlc} \nSkipped Age Restricted: {skipped_age_restricted} \nDemo Games: {demo_games_count}")


if __name__ == "__main__":
    main()
