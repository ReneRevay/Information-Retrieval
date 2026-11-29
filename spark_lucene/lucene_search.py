r"""
    docker run --rm -v "C:\Rene\1_semester_ing\vinf\project:/project" -w /project/spark_lucene coady/pylucene python lucene_search.py "open world rpg"
    ... python lucene_search.py "open world rpg" --top 5 --operator AND
    ... python lucene_search.py "zelda~" --year 1990 2000
    ... python lucene_search.py "developers:valve" --min-metacritic 85 --max-price 10
"""

import argparse
import time

import lucene
from java.lang import Float
from java.nio.file import Paths
from java.util import HashMap
from org.apache.lucene.analysis.standard import StandardAnalyzer
from org.apache.lucene.document import FloatPoint, IntPoint
from org.apache.lucene.index import DirectoryReader
from org.apache.lucene.queryparser.classic import MultiFieldQueryParser, QueryParser
from org.apache.lucene.search import BooleanClause, BooleanQuery, IndexSearcher
from org.apache.lucene.store import FSDirectory

from lucene_indexer import DEFAULT_INPUT, INDEX_DIR, OUTPUT_DIR, build_index

SEARCH_OUTPUT = OUTPUT_DIR / "lucene_search_output.txt"

BOOSTS = {
    "title": 5.0, "title_wiki": 4.0,
    "tags": 2.0, "genres": 2.0, "genre": 2.0, "series": 2.0,
    "short_description": 1.5,
    "developers": 1.0, "publishers": 1.0,
    "reviews": 1.0, "release_date": 1.0, "price_text": 1.0, "minimum_requirements": 1.0,
    "director": 1.0, "producer": 1.0, "designer": 1.0, "programmer": 1.0,
    "artist": 1.0, "writer": 1.0, "composer": 1.0,
    "platforms": 1.0, "modes": 1.0, "engine": 1.0,
    "gameplay": 1.0, "categories": 1.0,
    "more_like_this": 0.5,   
}

WIKI_RESULT_FIELDS = [
    ("Director", "director"), ("Producer", "producer"), ("Designer", "designer"),
    ("Programmer", "programmer"), ("Artist", "artist"), ("Writer", "writer"),
    ("Platforms", "platforms"), ("Genre", "genre"), ("Modes", "modes"),
    ("Engine", "engine"), ("Series", "series"), ("Composer", "composer"),
    ("Release year", "release_year"), ("Metacritic", "metacritic"),
]
NOT_PROVIDED = "** Not Provided! **"


def ensure_index(args):
    """Create the index on the first search"""
    directory = FSDirectory.open(Paths.get(str(INDEX_DIR)))
    exists = DirectoryReader.indexExists(directory)
    directory.close()
    if exists:
        return

    input_path = OUTPUT_DIR / args.input
    if not input_path.is_file():
        raise SystemExit(f"Input file not found: {input_path}")
    print("Lucene index not yet created.")
    print("Running the indexer to create it. Please wait.")
    started = time.time()
    count = build_index(input_path, INDEX_DIR)
    print(f"Indexed {count:,} documents into {INDEX_DIR} ({time.time() - started:.1f} s)")


def build_query(args, analyzer):
    # 1. the text query, searched in all BOOSTS fields at once
    boosts = HashMap()
    for field, boost in BOOSTS.items():
        boosts.put(field, Float(boost))
    parser = MultiFieldQueryParser(list(BOOSTS), analyzer, boosts)
    if args.operator == "AND":
        parser.setDefaultOperator(QueryParser.Operator.AND) # OR is default so no check
    text_query = MultiFieldQueryParser.parse(parser, args.query)

    # 2. combine it with number ranges (slide 10: BooleanQuery).
    #    MUST   = has to match and counts for the score
    #    FILTER = has to match but does NOT change the score
    builder = BooleanQuery.Builder()
    builder.add(text_query, BooleanClause.Occur.MUST)
    if args.year:
        builder.add(IntPoint.newRangeQuery("release_year", args.year[0], args.year[1]), BooleanClause.Occur.FILTER)
    if args.min_metacritic is not None:
        builder.add(IntPoint.newRangeQuery("metacritic", args.min_metacritic, 100), BooleanClause.Occur.FILTER)
    if args.max_price is not None:
        builder.add(FloatPoint.newRangeQuery("price", 0.0, args.max_price), BooleanClause.Occur.FILTER)
    return builder.build()


def format_result(doc, rank, score) -> list:
    price = doc.get("price")
    price = f"{float(price):.2f}".replace(".", ",") if price is not None else ""  # Steam style: 7,77
    if doc.get("app_id"):
        lines = [
            f"{rank}. {doc.get('title')}",
            f"   App ID: {doc.get('app_id')} | Score: {score:.4f}",
            f"   Release date: {doc.get('release_date') or ''} | Price: {price} | Reviews: {doc.get('reviews') or ''}",
            f"   Publishers: {doc.get('publishers') or ''} | Developers: {doc.get('developers') or ''}",
            f"   Genres: {doc.get('genres') or ''}",
            f"   Tags: {doc.get('tags') or ''}",
        ]
    else:   # game only on Wikipedia (full outer join)
        lines = [
            f"{rank}. {doc.get('title')}",
            f"   App ID: not in Steam data | Score: {score:.4f}",
            f"   Genres: {doc.get('genres') or ''}",
        ]
    if doc.get("title_wiki"):
        lines.append(f"   Wikipedia: {doc.get('title_wiki')} (page {doc.get('page_id')})")
        lines.extend(f"      {label}: {doc.get(field) or NOT_PROVIDED}" for label, field in WIKI_RESULT_FIELDS)
    lines.append("")
    return lines


def save_results(args, query, results):
    year = f"{args.year[0]}-{args.year[1]}" if args.year else "-"
    min_metacritic = args.min_metacritic if args.min_metacritic is not None else "-"
    max_price = args.max_price if args.max_price is not None else "-"
    with SEARCH_OUTPUT.open("a", encoding="utf-8") as fh:
        fh.write(
            f"Query: {args.query}\n"
            f"Lucene query: {query}\n"
            f"Input: {args.input} | Operator: {args.operator} | Top: {args.top} | "
            f"Year: {year} | Min metacritic: {min_metacritic} | Max price: {max_price}\n"
            f"{'-' * 60}\n"
        )
        for lines in results:
            fh.write("\n".join(lines) + "\n")
        fh.write(f"{'=' * 60}\n\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("query", type=str, help="Lucene query, e.g. \"open world rpg\"")
    parser.add_argument("--input", type=str, help="Joined .tsv file name in spark/output", default=DEFAULT_INPUT)
    parser.add_argument("--top", type=int, default=10, help="How many results to save")
    parser.add_argument("--operator", choices=["AND", "OR"], default="OR", help="Default operator between words")
    parser.add_argument("--year", nargs=2, type=int, metavar=("FROM", "TO"), help="Release year range")
    parser.add_argument("--min-metacritic", type=int, help="Minimum Metacritic score")
    parser.add_argument("--max-price", type=float, help="Maximum Steam price")
    args = parser.parse_args()

    lucene.initVM(vmargs=["-Djava.awt.headless=true"])
    ensure_index(args)

    reader = DirectoryReader.open(FSDirectory.open(Paths.get(str(INDEX_DIR))))
    searcher = IndexSearcher(reader)
    analyzer = StandardAnalyzer()

    try:
        query = build_query(args, analyzer)
    except lucene.JavaError as error:
        raise SystemExit(f"Invalid query: {error.getJavaException().getMessage()}")

    hits = searcher.search(query, args.top).scoreDocs
    stored = searcher.storedFields()
    results = [format_result(stored.document(hit.doc), rank, hit.score) for rank, hit in enumerate(hits, 1)]
    reader.close()

    if not results:
        print(f"0 results for {args.query!r}")
    else:
        save_results(args, query, results)
        print(f"{len(results)} results for {args.query!r} appended to {SEARCH_OUTPUT}")
