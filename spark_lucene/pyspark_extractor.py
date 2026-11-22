import argparse
import time
from pathlib import Path

from pyspark import StorageLevel
from pyspark.sql import DataFrame, SparkSession, functions as F

from wiki_normalize import normalize_text, normalize_wiki

BASE_DIR = Path(__file__).resolve().parent
INPUT_DIR = BASE_DIR / "input"
OUTPUT_DIR = BASE_DIR / "output"
INPUT_CHOICES = ["snippets", "full"]

PAGE_SEPARATOR = "</page>"

TITLE_RE = r"<title>(.*?)(?:\s*\([^)]*\))?</title>"
NS_RE = r"<ns>(.*?)</ns>"
PAGE_ID_RE = r"<id>(.*?)</id>" 
REDIRECT_RE = r'<redirect\s+title="([^"]*)"\s*/>'
# [[Category:Name]] or [[Category:Name|sort key]] -> "Name" (stops before "|" or "]")
CATEGORIES_RE = r"\[\[Category:\s*([^\]|]*)"
# [[Category:2017 video games]] -> "2017" (the first one is usually the original release)
RELEASE_YEAR_RE = r"\[\[Category:\s*(\d{4}) video games"
# {{Video game reviews | MC = PC: 79/100<br>PS4: 81/100 ...}} -> "79" (first score on the MC line)
METACRITIC_RE = r"(?i)\|\s*MC\s*=[^\n]*?(\d{1,3})/100"
GAMEPLAY_RE = r"(?is)\n==[ \t]*[^=\n]*\bgameplay\b[^=\n]*==[ \t]*\n(.*?)(?=\n==[^=]|</text>)"

# --- video game filter ---------------------------------------------------------
# {{Infobox video game}} 
GAME_INFOBOX_RE = (
    r"(?i)\{\{\s*(?:Infobox[ _]+(?:video[ _]+games?|VG|Videogame|Arcade[ _]+game|arcade)|GameInfobox)"
    r"\s*(?:\||\}\}|<!--)"
)
# [[Category:2016 video games]]
CATEGORY_RE = r"(?i)\[\[\s*Category\s*:\s*\d{4}\s+video\s+games\s*(?:\||\]\])"

# Columns written to the .tsv, in this order
TSV_COLUMNS = [
    "title", "page_id", "ns",
    "director", "producer", "designer", "programmer",
    "artist", "writer", "platforms", "genre", "modes",
    "release_year", "metacritic", "engine", "series", "composer",
    "categories",
    "gameplay",
]


def find_dumps(inputs: str) -> list:
    """All .bz2 files in spark/input/<inputs>/, after checking the folder layout."""
    if not INPUT_DIR.is_dir():
        raise SystemExit(f"Input folder not found: {INPUT_DIR}")
    for name in INPUT_CHOICES:
        if not (INPUT_DIR / name).is_dir():
            raise SystemExit(f"Missing folder: {INPUT_DIR / name}")

    dumps = sorted((INPUT_DIR / inputs).glob("*.bz2"))
    if not dumps:
        raise SystemExit(f"No .bz2 files in {INPUT_DIR / inputs}")
    return dumps


def infobox_field_re(field: str) -> str:
    return r"(?s)" + GAME_INFOBOX_RE + r".*?\n\s*\|\s*" + field + r"\s*=[ \t]*([^\n]*)"


def read_pages(spark: SparkSession, dumps) -> DataFrame:
    return (
        spark.read.option("lineSep", PAGE_SEPARATOR).text([str(p) for p in dumps])
        .withColumnRenamed("value", "page")
    )


def extract_fields(pages: DataFrame) -> DataFrame:
    """Regex-extract the fields from each page"""
    return pages.select(
        "page",
        F.regexp_extract("page", TITLE_RE, 1).alias("title"),
        F.regexp_extract("page", NS_RE, 1).alias("ns"),
        F.regexp_extract("page", PAGE_ID_RE, 1).alias("page_id"),
        F.regexp_extract("page", REDIRECT_RE, 1).alias("redirect"),
        normalize_wiki(F.regexp_extract("page", infobox_field_re("director"), 1)).alias("director"),
        normalize_wiki(F.regexp_extract("page", infobox_field_re("producer"), 1)).alias("producer"),
        normalize_wiki(F.regexp_extract("page", infobox_field_re("designer"), 1)).alias("designer"),
        normalize_wiki(F.regexp_extract("page", infobox_field_re("programmer"), 1)).alias("programmer"),
        normalize_wiki(F.regexp_extract("page", infobox_field_re("artist"), 1)).alias("artist"),
        normalize_wiki(F.regexp_extract("page", infobox_field_re("writer"), 1)).alias("writer"),
        normalize_wiki(F.regexp_extract("page", infobox_field_re("platforms"), 1)).alias("platforms"),
        normalize_wiki(F.regexp_extract("page", infobox_field_re("genre"), 1)).alias("genre"),
        normalize_wiki(F.regexp_extract("page", infobox_field_re("modes"), 1)).alias("modes"),
        normalize_wiki(F.regexp_extract("page", infobox_field_re("engine"), 1)).alias("engine"),
        normalize_wiki(F.regexp_extract("page", infobox_field_re("series"), 1)).alias("series"),
        normalize_wiki(F.regexp_extract("page", infobox_field_re("composer"), 1)).alias("composer"),
        F.regexp_extract("page", RELEASE_YEAR_RE, 1).alias("release_year"),
        F.regexp_extract("page", METACRITIC_RE, 1).alias("metacritic"),
        F.array_join(F.regexp_extract_all("page", F.lit(CATEGORIES_RE), 1), "; ").alias("categories"),
        normalize_text(F.regexp_extract("page", GAMEPLAY_RE, 1)).alias("gameplay"),
    )


def game_pages(spark: SparkSession, dumps) -> DataFrame:
    """Video game articles: ns = 0, not a redirect, game infobox or year category."""
    pages = extract_fields(read_pages(spark, dumps))
    return (
        pages
        .filter(F.col("ns") == "0") # articles only
        .filter(F.col("redirect") == "") # redirect may be tagget with categoty "video games .*?", keep only pages without redirect tags
        .filter(F.col("page").rlike(GAME_INFOBOX_RE) | F.col("page").rlike(CATEGORY_RE)) # keep only pages that have video game related categories or infobox template
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--inputs", type=str, help="On which wiki dump data do you want to run the pyspark extractor?", default="snippets", choices=INPUT_CHOICES)
    parser.add_argument("--output", type=str, help="What should the resulting file be called?", default="wiki_games")
    args = parser.parse_args()

    dumps = find_dumps(args.inputs)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    pages_path = OUTPUT_DIR / f"{args.output}.txt"
    tsv_path = OUTPUT_DIR / f"{args.output}.tsv"

    print(f"Input files ({args.inputs}):")
    for d in dumps:
        print(f"  {d.name}")

    spark = (
        SparkSession.builder
        .master("local[*,3]")
        .config("spark.driver.memory", "4g")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("ERROR")
    started = time.time()

    try:
        games = game_pages(spark, dumps)
        games = games.persist(StorageLevel.DISK_ONLY)
        total = games.count()

        with pages_path.open("w", encoding="utf-8") as pages_file, tsv_path.open("w", encoding="utf-8") as tsv_file:
            tsv_file.write("\t".join(TSV_COLUMNS) + "\n")
            for row in games.toLocalIterator():
                pages_file.write(row["page"] + "\n\n")
                tsv_file.write("\t".join(row[c] for c in TSV_COLUMNS) + "\n")

        print(f"Video game pages: {total:,}")
        print(f"Wrote {pages_path}")
        print(f"Wrote {tsv_path}")
        print(f"Took {(time.time() - started) / 60:.1f} min")
    finally:
        spark.stop()
