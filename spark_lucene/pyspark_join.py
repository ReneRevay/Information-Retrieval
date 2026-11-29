import argparse
import csv
import time
import unicodedata
from pathlib import Path

from pyspark.sql import Column, DataFrame, SparkSession, Window, functions as F

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "output"
STEAM_TSV = BASE_DIR.parent / "python" / "output" / "extracted.tsv"

HTML_ENTITIES = [("&quot;", '"'), ("&#0?39;", "'"), ("&apos;", "'"),
                 ("&lt;", "<"), ("&gt;", ">"), ("&nbsp;", " "), ("&amp;", "&")]


def _char_map():
    src, dst = [], []
    for code in range(0x00C0, 0x0250):
        ch = chr(code)
        base = "".join(c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c))
        if len(base) == 1 and base != ch:
            src.append(ch)
            dst.append(base)
    return "".join(src), "".join(dst)


CHARS_FROM, CHARS_TO = _char_map()


def title_key(col: Column) -> Column:
    c = col
    for entity, char in HTML_ENTITIES:
        c = F.regexp_replace(c, entity, char)
    c = F.regexp_replace(c, "[™®©]", "")
    c = F.translate(c, CHARS_FROM, CHARS_TO)
    c = F.lower(c)
    c = F.regexp_replace(c, "&", " and ")
    c = F.regexp_replace(c, r"(?U)[^\w\s]|\p{M}", " ")
    return F.trim(F.regexp_replace(c, r"(?U)\s+", " "))


def read_steam(spark: SparkSession) -> DataFrame:
    return (
        spark.read
        .option("header", True)
        .option("sep", "\t")
        .option("quote", '"')
        .option("escape", '"')
        .csv(str(STEAM_TSV))
    )


def read_wiki(spark: SparkSession, path: Path) -> DataFrame:
    return (
        spark.read
        .option("header", True)
        .option("sep", "\t")
        .option("quote", "\u0000")
        .csv(str(path))
    )


def first_per_key(df: DataFrame, *order: Column) -> DataFrame:
    window = Window.partitionBy("key").orderBy(*order)
    return df.withColumn("_rank", F.row_number().over(window)).filter(F.col("_rank") == 1).drop("_rank")


def join_games(spark: SparkSession, wiki_path: Path) -> DataFrame:
    steam = read_steam(spark).withColumn("key", title_key(F.col("title")))
    steam = first_per_key(steam, F.col("app_id").try_cast("long").asc())

    wiki = (
        read_wiki(spark, wiki_path)
        .withColumnRenamed("title", "title_wiki")
        .withColumn("key", title_key(F.col("title_wiki")))
    )
    steam_year = steam.select("key", F.regexp_extract("release_date", r"(\d{4})", 1).try_cast("int").alias("_steam_year"))
    wiki_year = F.col("release_year").try_cast("int")
    fits = wiki_year.isNotNull() & (wiki_year <= F.col("_steam_year"))
    wiki = first_per_key(
        wiki.join(steam_year, on="key", how="left"),
        fits.desc_nulls_last(),
        F.when(fits, wiki_year).desc_nulls_last(),
        F.col("page_id").try_cast("long").asc(),
    ).drop("_steam_year")

    wiki_columns = [c for c in wiki.columns if c != "key"]
    joined = steam.join(wiki, on="key", how="full_outer")

    resolved = {
        "title": F.coalesce(F.col("title"), F.col("title_wiki")).alias("title"),
        "genres": F.coalesce(F.col("genres"), F.col("genre")).alias("genres"),
    }
    steam_columns = [resolved.get(c, F.col(c)) for c in steam.columns if c != "key"]
    return joined.select(*steam_columns, "key", *wiki_columns)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--wiki", type=str, help="Name of the extractor .tsv in spark/output (no extension)", default="wiki_games")
    parser.add_argument("--output", type=str, help="Name of the joined .tsv (no extension)", default="steam_wiki_joined")
    args = parser.parse_args()

    wiki_path = OUTPUT_DIR / f"{args.wiki}.tsv"
    output_path = OUTPUT_DIR / f"{args.output}.tsv"
    for path in (STEAM_TSV, wiki_path):
        if not path.is_file():
            raise SystemExit(f"Input file not found: {path}")

    spark = (
        SparkSession.builder
        .master("local[*,3]") 
        .config("spark.driver.memory", "4g")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("ERROR")
    started = time.time()

    try:
        joined = join_games(spark, wiki_path)

        rows = both = steam_only = wiki_only = 0
        matched_games = set()
        with output_path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh, delimiter="\t")
            writer.writerow(joined.columns)
            for row in joined.toLocalIterator():
                writer.writerow(["" if v is None else v for v in row])
                rows += 1
                if row["app_id"] is None:
                    wiki_only += 1
                elif row["title_wiki"] is None:
                    steam_only += 1
                else:
                    both += 1
                    matched_games.add(row["app_id"])

        print(f"Rows written to the joined .tsv              : {rows}")
        print(f"Rows from Steam and Wikipedia (joined)       : {both}")
        print(f"Rows only from Steam                         : {steam_only}")
        print(f"Rows only from Wikipedia                     : {wiki_only}")
        print(f"Unique Steam games joined with Wikipedia     : {len(matched_games)}")
        print(f"Wrote {output_path}")
        print(f"Took {(time.time() - started) / 60:.1f} min")
    finally:
        spark.stop()
