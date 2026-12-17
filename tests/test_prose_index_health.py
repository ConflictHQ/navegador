"""
Prose search failing loudly rather than returning nothing (#208).

Two separate things made `search` answer every query with an empty list while
reporting no error. The index was never created, because the creation call used
a procedure signature that no longer exists and the failure was swallowed. And
the query string went to the full-text engine raw, so anything with punctuation
in it -- a pasted traceback, a Windows path -- raised a syntax error that was
swallowed too.

Both produce the same symptom and neither produces a message, which is why this
survived in a shipped feature. These tests pin the symptom, not the mechanism:
each one asserts that a search a user would actually type comes back with the
file it is about.
"""

import pytest

from navegador.graph import GraphStore
from navegador.graph.prose import ProseIndex, query_terms

SOURCE = '''
# Rate limiting is applied per user, not per token.
def get_user_by_id(user_id):
    """Look up a user."""
    if user_id is None:
        raise TypeError("NoneType object is not subscriptable in lookup")
    return {"sql": "SELECT * FROM users WHERE id = %s"}
'''


@pytest.fixture
def indexed(tmp_path):
    store = GraphStore.sqlite(str(tmp_path / "prose.db"))
    index = ProseIndex(store)
    assert index.index_file("src/auth.py", SOURCE)
    return index


class TestTheIndexIsActuallyCreated:
    def test_indexed_prose_is_findable(self, indexed):
        """
        The #208 regression. Before the fix `ensure_index` raised on every call
        and the error was discarded, so this search matched nothing.
        """
        assert indexed.search("rate limiting")[0]["path"] == "src/auth.py"

    def test_indexing_twice_is_not_an_error(self, indexed):
        """
        There is no IF NOT EXISTS form, so a second create raises "already
        indexed". That one message stays ignored; see the next test for the
        rest.
        """
        indexed.ensure_index()
        assert indexed.index_file("src/other.py", SOURCE)
        assert indexed.search("rate limiting")

    def test_an_index_that_cannot_be_created_is_raised_not_swallowed(self):
        """
        The behaviour the whole issue is about. A stub store is used rather than
        a real one because the graph database is not what is under test here --
        the question is whether this module reports a failure it cannot fix, and
        a working store has no way to produce one.
        """

        class Refusing:
            def query(self, *_args, **_kwargs):
                raise RuntimeError("Received 4 arguments to procedure, expected at most 1")

        with pytest.raises(RuntimeError, match="expected at most 1"):
            ProseIndex(Refusing()).ensure_index()


class TestAPasteIsAQuery:
    def test_a_pasted_traceback_finds_its_file(self, indexed):
        """
        The case the module exists for. Raw, this reaches the engine as syntax
        and fails at the colon in "TypeError:".
        """
        pasted = "TypeError: 'NoneType' object is not subscriptable"
        assert indexed.search(pasted)[0]["path"] == "src/auth.py"

    def test_a_windows_path_does_not_fail(self, indexed):
        """Backslashes and the drive colon are syntax to the engine."""
        assert indexed.search(r"C:\projects\web\src\auth.py") == []

    def test_punctuation_only_is_an_empty_search(self, indexed):
        assert indexed.search("!!!") == []
        assert indexed.search("   ") == []

    def test_an_unindexed_graph_still_answers_empty(self, tmp_path):
        """
        Kept from the original suite: no index is an absence of answer. It holds
        without a handler, because the engine returns no rows rather than
        failing -- which is why the handler that hid #208 was never needed for
        this case.
        """
        store = GraphStore.sqlite(str(tmp_path / "empty.db"))
        assert ProseIndex(store).search("anything") == []


class TestQueryTerms:
    def test_punctuation_becomes_separators(self):
        assert query_terms("TypeError: 'NoneType' object") == "TypeError NoneType object"

    def test_underscores_and_digits_survive(self):
        assert query_terms("get_user_by_id(42)") == "get_user_by_id 42"

    def test_nothing_to_search_is_empty(self):
        assert query_terms("-- :: //") == ""
