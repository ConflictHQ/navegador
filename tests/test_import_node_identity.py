"""Import keeps nodes distinct, and says so honestly (#198).

Two defects with one symptom. `FileText` carries its identity in `props.path` and has an
empty `name` by design, but it was not in the path-keyed label set, so every one of them
merged onto `MERGE (n:FileText {name: ''})` -- 2,393 nodes became 1. And the returned node
count was the length of the input, a number that cannot disagree with the file it was read
from, so the loss reported as success.

The second half is why the first went unnoticed for a release. `ProseIndex.index_file`
writes its own path-keyed MERGE, so a from-scratch ingest produced every node and only the
seeded path -- import an export, then ingest on top -- lost them. That is the path a fresh
clone or a git worktree takes, because the graph db is gitignored.

The edge count was given the same treatment in #173; `create_edge` reports whether both
endpoints matched. These tests pin the node side to the same standard.
"""

import json

import pytest

from navegador.graph import GraphStore
from navegador.graph.interchange import FORMAT, export_conflict_kg, import_conflict_kg
from navegador.graph.prose import ProseIndex

SOURCE = '''
# A comment worth indexing.
def handler(request):
    """Docstring."""
    raise ValueError("boom")
'''


@pytest.fixture
def new_store(tmp_path):
    """Opens real embedded stores and closes them afterwards.

    Each one is a live `redis-server` until it is closed, and an unclosed store outlives
    the test that made it (#209). A factory rather than a single store because the
    round-trip test needs a source and a target.
    """
    opened = []

    def make(name):
        store = GraphStore.sqlite(str(tmp_path / name))
        opened.append(store)
        return store

    yield make
    for store in opened:
        store.close()


def payload(nodes, edges=()):
    return {"format": FORMAT, "nodes": list(nodes), "edges": list(edges)}


def write(tmp_path, data, name="graph.json"):
    path = tmp_path / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


class TestFileTextSurvivesImport:
    def test_a_round_trip_keeps_every_file(self, tmp_path, new_store):
        """The reported defect: export then import, and all but one node is gone."""
        source = new_store("source.db")
        index = ProseIndex(source)
        paths = [f"src/module_{n}.py" for n in range(12)]
        for path in paths:
            assert index.index_file(path, SOURCE)

        exported = tmp_path / "export.json"
        export_conflict_kg(source, exported)

        target = new_store("target.db")
        result = import_conflict_kg(target, exported)

        landed = target.query("MATCH (n:FileText) RETURN n.path ORDER BY n.path").result_set
        assert [row[0] for row in landed] == sorted(paths)
        assert result["nodes"] == len(paths)

    def test_two_empty_named_nodes_are_two_nodes(self, new_store):
        """The mechanism, without the interchange layer: `path` is the identity."""
        store = new_store("store.db")
        store.create_node("FileText", {"path": "a.py", "literals": "first"})
        store.create_node("FileText", {"path": "b.py", "literals": "second"})
        rows = store.query("MATCH (n:FileText) RETURN count(n)").result_set
        assert rows[0][0] == 2

    def test_edges_still_find_their_endpoints(self, tmp_path, new_store):
        """Changing the merge key must not strand edges: `merge_key` has to agree with
        `create_node`, and they read the same label set."""
        data = payload(
            nodes=[
                {"id": "File:a.py:", "type": "File", "name": "a.py", "props": {"path": "a.py"}},
                {"id": "FileText:a.py:", "type": "FileText", "name": "", "props": {"path": "a.py"}},
            ],
            edges=[{"source": "File:a.py:", "target": "FileText:a.py:", "type": "HAS_TEXT"}],
        )
        store = new_store("edges.db")
        result = import_conflict_kg(store, write(tmp_path, data))
        assert result["edges"] == 1
        rows = store.query("MATCH (:File)-[:HAS_TEXT]->(t:FileText) RETURN t.path").result_set
        assert [row[0] for row in rows] == ["a.py"]


class TestTheCountCanDisagree:
    def test_colliding_keys_are_reported_not_counted_twice(self, tmp_path, new_store):
        """A count equal to the input length is unfalsifiable. Two nodes that genuinely
        share a merge key are one node afterwards, and the number must say so."""
        data = payload(
            nodes=[
                {"id": "Concept:one", "type": "Concept", "name": "shared", "props": {}},
                {"id": "Concept:two", "type": "Concept", "name": "shared", "props": {}},
                {"id": "Concept:three", "type": "Concept", "name": "distinct", "props": {}},
            ]
        )
        store = new_store("collide.db")
        result = import_conflict_kg(store, write(tmp_path, data))

        assert result["nodes"] == 2, "three read, two distinct keys, two nodes"
        rows = store.query("MATCH (n:Concept) RETURN count(n)").result_set
        assert rows[0][0] == result["nodes"]

    def test_the_count_matches_the_store_for_a_clean_import(self, tmp_path, new_store):
        data = payload(
            nodes=[
                {"id": "Concept:a", "type": "Concept", "name": "a", "props": {}},
                {"id": "Concept:b", "type": "Concept", "name": "b", "props": {}},
            ]
        )
        store = new_store("clean.db")
        result = import_conflict_kg(store, write(tmp_path, data))
        rows = store.query("MATCH (n) RETURN count(n)").result_set
        assert result["nodes"] == rows[0][0] == 2

    def test_a_collision_is_logged(self, tmp_path, new_store, caplog):
        """Silence is what let this ship: the loss has to be visible in the run."""
        data = payload(
            nodes=[
                {"id": "Concept:one", "type": "Concept", "name": "same", "props": {}},
                {"id": "Concept:two", "type": "Concept", "name": "same", "props": {}},
            ]
        )
        store = new_store("logged.db")
        with caplog.at_level("WARNING"):
            import_conflict_kg(store, write(tmp_path, data))
        assert any("merged onto an earlier" in record.message for record in caplog.records)


if __name__ == "__main__":
    pytest.main([__file__])
