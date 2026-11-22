import csv
from pathlib import Path

import lucene
from java.nio.file import Paths
from org.apache.lucene.analysis.standard import StandardAnalyzer
from org.apache.lucene.document import (
    Document, Field, FloatPoint, IntPoint, StoredField, StringField, TextField,
)
from org.apache.lucene.index import IndexWriter, IndexWriterConfig
from org.apache.lucene.store import FSDirectory

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "output"
DEFAULT_INPUT = "steam_wiki_joined.tsv"
INDEX_DIR = OUTPUT_DIR / "lucene_index"

TEXT_FIELDS = [
    "title", "short_description", "genres", "tags", "developers", "publishers",
    "title_wiki", "director", "producer", "designer",
    "programmer", "artist", "writer", "composer", "platforms", "genre", "modes",
    "engine", "series", "categories", "gameplay",
    "reviews", "release_date", "minimum_requirements",
    "price_text",
    "more_like_this",
]
KEYWORD_FIELDS = ["app_id", "page_id"]
INT_FIELDS = ["release_year", "metacritic"]
FLOAT_FIELDS = ["price"]


def to_int(value: str):
    try:
        return int(float(value))
    except ValueError:
        return None


def to_float(value: str):
    try:
        return float(value.replace(",", "."))
    except ValueError:
        return None


def make_document(row: dict) -> Document:
    doc = Document()
    for name in TEXT_FIELDS:
        if row.get(name):
            doc.add(TextField(name, row[name], Field.Store.YES))
    for name in KEYWORD_FIELDS:
        if row.get(name):
            doc.add(StringField(name, row[name], Field.Store.YES))
    for name in INT_FIELDS:
        number = to_int(row.get(name) or "")
        if number is not None:
            doc.add(IntPoint(name, number))
            doc.add(StoredField(name, number))
    for name in FLOAT_FIELDS:
        number = to_float(row.get(name) or "")
        if number is not None:
            doc.add(FloatPoint(name, number))
            doc.add(StoredField(name, number))
    return doc


def load_titles(input_path: Path) -> dict:
    csv.field_size_limit(10_000_000)
    with input_path.open(encoding="utf-8", newline="") as fh:
        return {row["app_id"]: row["title"] for row in csv.DictReader(fh, delimiter="\t") if row.get("app_id")}


def similar_titles(ids: str, titles: dict) -> str:
    return "; ".join(titles[i.strip()] for i in ids.split("|") if i.strip() in titles)


def build_index(input_path: Path, index_dir: Path) -> int:
    store = FSDirectory.open(Paths.get(str(index_dir)))
    config = IndexWriterConfig(StandardAnalyzer())
    config.setOpenMode(IndexWriterConfig.OpenMode.CREATE)   # CREATE = replace an existing index
    writer = IndexWriter(store, config)

    csv.field_size_limit(10_000_000)
    titles = load_titles(input_path)
    count = 0
    try:
        with input_path.open(encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh, delimiter="\t"):
                row["price_text"] = row.get("price") or ""
                row["more_like_this"] = similar_titles(row.get("more_like_this") or "", titles)
                writer.addDocument(make_document(row))
                count += 1
        writer.commit()
    finally:
        writer.close()
        store.close()
    return count
