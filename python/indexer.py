import csv
import os
import re
from collections import Counter

OUTPUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "output")


class Indexer:
    EXTRACTED_DATA = os.path.join(OUTPUT_DIR, "extracted.tsv")
    INDEX_FILE = os.path.join(OUTPUT_DIR, "index.txt")

    NON_WORD_RE = re.compile(r"[^\w\s]+")

    def __init__(
        self,
        extracted_data=EXTRACTED_DATA,
        index_file=INDEX_FILE,
    ):
        self.extracted_data = extracted_data
        self.index_file = index_file
        self.index = {}

    def load_app_titles(self):
        app_titles = {}

        with open(
            self.extracted_data,
            encoding="utf-8",
            newline="",
        ) as extracted_data:
            reader = csv.DictReader(extracted_data, delimiter="\t")

            for row in reader:
                app_id = row.get("app_id", "").strip()
                title = row.get("title", "").strip()

                if app_id and title:
                    app_titles[app_id] = title

        return app_titles

    def resolve_similar_games(self, similar_games, app_titles):
        resolved = []

        for game_id in similar_games:
            game_id = game_id.strip()

            if not game_id:
                continue

            title = app_titles.get(game_id)

            if title:
                resolved.append(title)

        return resolved

    def normalize_field(self, field):
        field = field.replace("|", " ")
        field = field.replace("\n", " ")
        field = field.lower()

        # Protect decimal prices such as 9,99 or 0,00.
        field = re.sub(r"(\d),(\d)", r"\1__COMMA__\2", field)

        # Remove remaining punctuation.
        field = self.NON_WORD_RE.sub(" ", field)

        # Restore the protected decimal commas.
        field = field.replace("__COMMA__", ",")

        return field.split()

    def build_index(self):
        if not os.path.exists(self.extracted_data):
            print(f"Input file does not exist: {self.extracted_data}")
            return False

        app_titles = self.load_app_titles()
        self.index = {}

        with open(
            self.extracted_data,
            encoding="utf-8",
            newline="",
        ) as extracted_data:
            reader = csv.DictReader(extracted_data, delimiter="\t")

            for row in reader:
                game_id = row.get("app_id", "").strip()

                if not game_id:
                    continue

                similar_ids = [
                    similar_id.strip()
                    for similar_id in row.get("more_like_this", "").split("|")
                    if similar_id.strip()
                ]

                row["more_like_this"] = "|".join(
                    self.resolve_similar_games(similar_ids, app_titles)
                )

                terms = []

                for field_name, field in row.items():
                    if field_name == "app_id":
                        continue

                    terms.extend(self.normalize_field(field))

                for term, frequency in Counter(terms).items():
                    self.index.setdefault(term, []).append(
                        (game_id, frequency)
                    )

        print(f"Indexed {len(self.index)} unique terms.")
        return True

    def save_index(self):
        with open(
            self.index_file,
            "w",
            encoding="utf-8",
        ) as index_file:
            for term in sorted(self.index):
                postings = self.index[term]

                postings_text = ", ".join(
                    f"({game_id}, {frequency})"
                    for game_id, frequency in postings
                )

                index_file.write(f"{term}: [{postings_text}]\n")

        print(f"Saved index to {self.index_file}.")

    def run(self):
        indexed = self.build_index()

        if not indexed:
            return

        self.save_index()
