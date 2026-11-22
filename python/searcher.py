import argparse
import csv
import math
import os
import re

from collections import Counter
from indexer import OUTPUT_DIR, Indexer

SEARCH_OUTPUT = os.path.join(OUTPUT_DIR, "search_output.txt")


class Searcher:
    POSTING_RE = re.compile(r"\(([^,]+),\s*(\d+)\)")

    def __init__(self):
        self.indexer = Indexer()
        self.index = {}

        if not os.path.exists(self.indexer.index_file):
            print(
                "Index lookup table not yet created.\n"
                "Running script to create it.\n"
                "Please wait."
            )
            self.indexer.run()

        self.load_index()

        self.document_ids = set()
        self.term_frequencies = {}
        self.document_frequencies = {}
        self.max_term_frequencies = {}

        for term, postings in self.index.items():
            self.document_frequencies[term] = len(postings)
            self.term_frequencies[term] = dict(postings)

            for game_id, frequency in postings:
                self.document_ids.add(game_id)

                self.max_term_frequencies[game_id] = max(
                    self.max_term_frequencies.get(game_id, 0),
                    frequency,
                )

        self.total_documents = len(self.document_ids)

        self.tf_functions = {
            "natural": self.natural_tf,
            "log": self.log_tf,
            "bool": self.bool_tf,
            "max": self.max_tf,
            "custom": self.custom_tf,
        }

        self.idf_functions = {
            "natural": self.natural_df,
            "idf": self.idf,
            "prob_idf": self.probabilistic_idf,
            "custom": self.custom_idf,
        }

    def df(self, index, term):
        if index is self.index:
            return self.document_frequencies.get(term, 0)

        return len(index.get(term, []))

    def tf(self, index, term, game_id):
        if index is self.index:
            return self.term_frequencies.get(term, {}).get(
                game_id, 0
            )

        return next(
            (
                frequency
                for posting_game_id, frequency in index.get(term, [])
                if posting_game_id == game_id
            ),
            0,
        )

    def natural_tf(self, index, term, game_id):
        return self.tf(index, term, game_id)

    def log_tf(self, index, term, game_id):
        frequency = self.tf(index, term, game_id)

        return (
            1 + math.log10(frequency)
            if frequency > 0
            else 0.0
        )

    def bool_tf(self, index, term, game_id):
        return int(self.tf(index, term, game_id) > 0)

    def max_tf(self, index, term, game_id, alpha=0.5):
        frequency = self.tf(index, term, game_id)

        if frequency == 0:
            return 0.0

        if index is self.index:
            max_frequency = self.max_term_frequencies[game_id]
        else:
            max_frequency = max(
                self.tf(index, other_term, game_id)
                for other_term in index
            )

        return alpha + (1 - alpha) * frequency / max_frequency

    def custom_tf(self, index, term, game_id, base=2):
        frequency = self.tf(index, term, game_id)

        if frequency == 0:
            return 0.0

        root = math.sqrt(frequency)
        return (root / (1 + root)) * (1 + math.log(frequency, base))

    def natural_df(self, index, term):
        return 1.0

    def idf(self, index, term):
        term_df = self.df(index, term)

        if term_df == 0:
            return 0.0

        return math.log10(
            self.total_documents / term_df
        )

    def probabilistic_idf(self, index, term):
        term_df = self.df(index, term)

        if term_df == 0:
            return 0.0

        return max(
            0.0,
            (self.total_documents - term_df) / term_df,
        )

    def custom_idf(self, index, term):
        term_df = self.df(index, term)

        if term_df == 0: return 0.0

        return math.log(self.total_documents / term_df) ** 3

    def overlap_score(self, document_vector):
        return sum(document_vector)


    def build_vector(
        self,
        query_tokens,
        game_id=None,
        tf_function=None,
        idf_function=None,
    ):
        if tf_function is None:
            tf_function = self.log_tf

        if idf_function is None:
            idf_function = self.idf

        query_counts = Counter(query_tokens)

        if game_id is None:
            # Adapt query counts to the TF functions' index format.
            tf_index = {
                term: [("__query__", count)]
                for term, count in query_counts.items()
            }
            document_id = "__query__"
        else:
            tf_index = self.index
            document_id = game_id

        weights = []

        for term in query_counts:
            if term not in self.index:
                weights.append(0.0)
                continue

            weight = (
                tf_function(tf_index, term, document_id)
                * idf_function(self.index, term)
            )

            weights.append(weight)

        return weights


    def boolean_search(self, query_terms, operator="OR"):
        result = None

        for term in query_terms:
            term_documents = {
                game_id
                for game_id, frequency in self.index.get(term, [])
            }

            if result is None:
                result = term_documents
            elif operator == "AND":
                result &= term_documents
            else:
                result |= term_documents

        return result if result is not None else set()


    def ranked_search(
        self,
        query_tokens,
        operator="OR",
        top_n=10,
        tf_function=None,
        idf_function=None,
    ):
        if tf_function is None:
            tf_function = self.log_tf

        if idf_function is None:
            idf_function = self.idf

        query_tokens = list(query_tokens)

        candidate_ids = self.boolean_search(
            query_tokens,
            operator,
        )

        results = []

        for game_id in candidate_ids:
            document_vector = self.build_vector(
                query_tokens,
                game_id=game_id,
                tf_function=tf_function,
                idf_function=idf_function,
            )

            score = self.overlap_score(document_vector)
            results.append((game_id, score))

        # Highest score first; game ID breaks ties.
        results.sort(
            key=lambda result: (-result[1], result[0])
        )

        return results[:top_n]


    def load_app_metadata(self, game_ids):
        wanted_ids = {
            str(game_id).strip()
            for game_id in game_ids
        }
        app_metadata = {}

        if not wanted_ids:
            return app_metadata

        with open(
            self.indexer.extracted_data,
            encoding="utf-8",
            newline="",
        ) as file:
            reader = csv.DictReader(file, delimiter="\t")

            for row in reader:
                app_id = row.get("app_id", "").strip()

                if app_id in wanted_ids:
                    app_metadata[app_id] = {
                        field: (
                            value.strip()
                            if isinstance(value, str)
                            else value
                        )
                        for field, value in row.items()
                    }

                    if len(app_metadata) == len(wanted_ids):
                        break

        return app_metadata


    def load_index(self):
        index = {}

        with open(
            self.indexer.index_file,
            "r",
            encoding="utf-8",
        ) as file:
            for line in file:
                line = line.strip()

                if not line:
                    continue

                term, postings_text = line.split(":", 1)
                term = term.strip()

                postings = [
                    (game_id.strip(), int(frequency))
                    for game_id, frequency
                    in self.POSTING_RE.findall(postings_text)
                ]

                index[term] = postings

        self.index = index
        return self.index


    def format_results(self, results):
        app_metadata = self.load_app_metadata(
            [game_id for game_id, score in results]
        )

        lines = []

        for rank, (game_id, score) in enumerate(results, start=1):
            app = app_metadata.get(str(game_id), {})

            lines.append(f"{rank}. {app.get('title')}")
            lines.append(f"   App ID: {game_id} | Score: {score:.4f}")
            lines.append(
                f"   Release date: {app.get('release_date')} | "
                f"Price: {app.get('price')} | "
                f"Reviews: {app.get('reviews')}"
            )
            lines.append(
                f"   Publishers: {app.get('publishers')} | "
                f"Developers: {app.get('developers')}"
            )
            lines.append(f"   Genres: {app.get('genres')}")
            lines.append(f"   Tags: {app.get('tags')}")
            lines.append("")

        return "\n".join(lines)


    def prompt_save_results(self, output_text, query, args):
        answer = input(
            "Append these results to search_output.txt? [y/N]: "
        ).strip().lower()

        if answer not in ("y", "yes"):
            print("Results were not saved.")
            return

        with open(SEARCH_OUTPUT, "a", encoding="utf-8") as file:
            file.write(
                f"Query: {query}\n"
                f"TF: {args.tf} | IDF: {args.idf} | "
                f"Operator: {args.operator} | Top: {args.top}\n"
                f"{'-' * 60}\n"
                f"{output_text}\n"
                f"{'=' * 60}\n\n"
            )

        print("Results appended to search_output.txt.")
    

    def parse_arguments(self):
        parser = argparse.ArgumentParser(
            description="Search and rank games using weighted overlap."
        )

        parser.add_argument(
            "--query",
            help="Search query. If omitted, you will be prompted.",
        )

        parser.add_argument(
            "--tf",
            choices=self.tf_functions,
            default="log",
            help="TF weighting method (default: log).",
        )

        parser.add_argument(
            "--idf",
            choices=self.idf_functions,
            default="idf",
            help="IDF weighting method (default: idf).",
        )

        parser.add_argument(
            "--operator",
            choices=["AND", "OR"],
            default="AND",
            help="Boolean search operator (default: AND).",
        )

        parser.add_argument(
            "--top",
            type=int,
            default=10,
            help="Number of results to return (default: 10).",
        )

        args = parser.parse_args()

        if args.top <= 0:
            parser.error("--top must be greater than zero.")

        return args

    def run(self):
        args = self.parse_arguments()

        query = (
            args.query
            if args.query is not None
            else input("Provide query to apply on corpus: ")
        )

        query_tokens = list(
            self.indexer.normalize_field(query)
        )

        if not query_tokens:
            print("The query contains no searchable terms.")
            return

        results = self.ranked_search(
            query_tokens,
            operator=args.operator,
            top_n=args.top,
            tf_function=self.tf_functions[args.tf],
            idf_function=self.idf_functions[args.idf],
        )

        if not results:
            print("No matching games found.")
            return

        output_text = self.format_results(results)
        print(output_text)
        self.prompt_save_results(output_text, query, args)


if __name__ == "__main__":
    searcher = Searcher()
    searcher.run()