"""Link stubs must not blank a Document body.

Against a real embedded store. GraphStore.create_node is MERGE plus an
unconditional SET, so this defect lives entirely in the write semantics: a
MagicMock records the call and proves nothing about what survives in the graph.

parse_file writes a stub Document for every [text](other.md) target so the
REFERENCES edge has something to point at. That stub used to carry content: "",
which overwrote the real body whenever the linking document was parsed after
the target. Walk order decides which documents lose their bodies, and
content_hash is written only by the target's own parse, so nothing downstream
saw the loss.
"""

import pytest

from navegador.graph import GraphStore
from navegador.ingestion.markdown import MarkdownParser

TARGET_BODY = "# Other Doc\\n\\nA body worth keeping.\\n"
LINKER_BODY = "# Index\\n\\nSee [other](other.md).\\n"


def _body(store, path):
    result = store.query("MATCH (d:Document {path: $path}) RETURN d.content", {"path": path})
    return result.result_set[0][0]


def _repo(root):
    root.mkdir(parents=True)
    (root / "other.md").write_text(TARGET_BODY)
    (root / "index.md").write_text(LINKER_BODY)
    return root.resolve()


@pytest.fixture
def store(tmp_path):
    return GraphStore.sqlite(str(tmp_path / "g.db"))


class TestLinkStubKeepsTheBody:
    def test_target_parsed_first_survives_the_linking_document(self, store, tmp_path):
        root = _repo(tmp_path / "a")
        parser = MarkdownParser()
        parser.parse_file(root / "other.md", root, store)
        parser.parse_file(root / "index.md", root, store)

        assert "A body worth keeping." in _body(store, "other.md")

    def test_stub_written_first_carries_the_real_body(self, store, tmp_path):
        root = _repo(tmp_path / "b")
        parser = MarkdownParser()
        parser.parse_file(root / "index.md", root, store)

        assert "A body worth keeping." in _body(store, "other.md")

    def test_both_walk_orders_agree(self, tmp_path):
        parser = MarkdownParser()
        bodies = []
        for tag, order in (("fwd", ("other.md", "index.md")), ("rev", ("index.md", "other.md"))):
            root = _repo(tmp_path / tag)
            store = GraphStore.sqlite(str(tmp_path / (tag + ".db")))
            for name in order:
                parser.parse_file(root / name, root, store)
            bodies.append(_body(store, "other.md"))

        assert bodies[0] == bodies[1]
