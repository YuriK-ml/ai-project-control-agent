"""BM25 + existing semantic search + equal-weight RRF, for Project Intelligence only.

Lexical scoring uses the current collection's texts and IDs in memory. It never
writes an index or generates document embeddings. The semantic branch calls the
unchanged search function once, with up to 20 candidates.
"""
from collections import Counter
import math
import re
import unicodedata
from types import SimpleNamespace

from src.rag.search import search


STOPWORDS = set("и в во на по к ко из за о об с со у от до для при а но или что это как какие также его ее их не ни же бы был была были быть который которая которые чем тем он она они мы вы я ты".split())
VOWELS = "аеиоуыэюя"


def russian_stem(word):
    """Russian Porter-style RV/R2 suffix stemming, without dictionaries/downloads."""
    if not re.fullmatch("[а-я]+", word):
        return word
    rv_match = re.search(f"[{VOWELS}]", word)
    if rv_match is None:
        return word
    offset = rv_match.end()
    prefix, rv = word[:offset], word[offset:]
    perfective = r"(?:ившись|ывшись|ивши|ывши|ив|ыв|(?<=[ая])(?:вшись|вши|в))$"
    rv, removed = re.subn(perfective, "", rv)
    if not removed:
        rv = re.sub(r"(?:ся|сь)$", "", rv)
        rv, adjective = re.subn(r"(?:ими|ыми|его|ого|ему|ому|ее|ие|ые|ое|ей|ий|ый|ой|ем|им|ым|ом|их|ых|ую|юю|ая|яя|ою|ею)$", "", rv)
        if adjective:
            rv = re.sub(r"(?:ивш|ывш|ующ|(?<=[ая])(?:ем|нн|вш|ющ|щ))$", "", rv)
        else:
            rv, verb = re.subn(r"(?:ила|ыла|ена|ейте|уйте|ите|или|ыли|ей|уй|ил|ыл|им|ым|ен|ило|ыло|ено|ят|ует|уют|ит|ыт|ены|ить|ыть|ишь|ую|ю|(?<=[ая])(?:ла|на|ете|йте|ли|й|л|ем|н|ло|но|ет|ны|ть|ешь|нно))$", "", rv)
            if not verb:
                rv = re.sub(r"(?:иями|ями|ами|ией|иям|ием|иях|ев|ов|ие|ье|еи|ии|ей|ой|ий|ям|ем|ам|ом|ах|ях|ию|ью|ия|ья|а|е|и|й|о|у|ы|ь|ю|я)$", "", rv)
    rv = re.sub("и$", "", rv)
    stem = prefix + rv
    # Derivational suffixes are removed only in R2 (after two VC sequences).
    regions = list(re.finditer(f"[{VOWELS}][^{VOWELS}]", stem))
    if len(regions) >= 2:
        boundary = regions[1].end()
        stem = stem[:boundary] + re.sub(r"ость?$", "", stem[boundary:])
    if stem.endswith("ь"):
        stem = stem[:-1]
    else:
        stem = re.sub(r"ейше?$", "", stem)
        stem = re.sub(r"нн$", "н", stem)
    return stem


def tokenize(text):
    text = unicodedata.normalize("NFC", text).casefold().replace("ё", "е")
    return [russian_stem(t) for t in re.findall(r"[а-яa-z]+|\d+(?:[.-]\d+)*", text)
            if t not in STOPWORDS]


class BM25:
    def __init__(self, records, k1=1.5, b=0.75):
        self.records, self.k1, self.b = records, k1, b
        self.terms = [Counter(tokenize(r["text"])) for r in records]
        self.lengths = [sum(t.values()) for t in self.terms]
        self.average = sum(self.lengths) / max(1, len(records))
        self.df = Counter(t for terms in self.terms for t in terms)

    def rank(self, query):
        result = []
        query_terms = sorted(set(tokenize(query)))
        for row, terms, length in zip(self.records, self.terms, self.lengths):
            score = 0.0
            for term in query_terms:
                freq = terms[term]
                if freq:
                    idf = math.log(1 + (len(self.records) - self.df[term] + 0.5) / (self.df[term] + 0.5))
                    score += idf * freq * (self.k1 + 1) / (freq + self.k1 * (1 - self.b + self.b * length / self.average))
            if score > 0:
                result.append({**row, "bm25_score": score})
        return sorted(result, key=lambda r: (-r["bm25_score"], r["id"]))


def fuse(semantic, lexical, candidates=20, k=60):
    """Equal-weight RRF, unique real chunk IDs; no source quotas or score mixing."""
    merged = {}
    for method, ranking in (("embeddings", semantic), ("bm25", lexical)):
        seen = set()
        for rank, row in enumerate(ranking[:candidates], 1):
            identity = row["id"]
            if identity in seen:
                continue
            seen.add(identity)
            entry = merged.setdefault(identity, {**row, "rrf_score": 0.0, "found_by": {}})
            entry["rrf_score"] += 1 / (k + rank)
            entry["found_by"][method] = rank
    return sorted(merged.values(), key=lambda r: (-r["rrf_score"], r["id"]))



def _signature(row):
    return row["source"], row["chunk"], row["part"], row["text"]


def search_hybrid(index, query, top_k=10):
    if type(top_k) is not int or top_k <= 0:
        raise ValueError("Invalid retrieval count")
    collection = index.collection()
    # Pin both branches to one collection even if active.json changes mid-request.
    semantic_hits = search(SimpleNamespace(collection=lambda: collection, embed=index.embed), query, top_k=20)
    raw = collection.get(include=["documents", "metadatas"])
    records = [{"id": identity, "text": text, **metadata}
               for identity, text, metadata in zip(raw["ids"], raw["documents"], raw["metadatas"])]
    lookup = {_signature(row): row for row in records}
    if len(lookup) != len(records):
        raise ValueError("Ambiguous chunk identity")
    semantic = [{**lookup[_signature(hit)], "distance": hit["distance"]} for hit in semantic_hits]
    ranked = fuse(semantic, BM25(records).rank(query))
    fields = ("source", "text", "clause", "section_number", "section_title", "scope", "chunk", "part", "kind")
    return [{**{key: row[key] for key in fields}, "distance": row.get("distance")}
            for row in ranked[:top_k]]
