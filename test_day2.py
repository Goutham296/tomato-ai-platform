from stream_guard import Guard
import pytest


@pytest.mark.parametrize(
    "pieces,expected",
    [
        (["Call 98765", "43210 today please now thanks"], "[PHONE]"),
        (["Email a@", "example.com now please thanks"], "[EMAIL]"),
        (["ID 1234 ", "5678 ", "9012 now please thanks"], "[AADHAAR]"),
        (["PAN ABC", "DE1234F now please thanks"], "[PAN]"),
    ],
)
def test_incremental_pii(pieces, expected):
    g = Guard()
    out = "".join(g.feed(p) for p in pieces) + g.flush()
    assert expected in out
    assert not any(
        x in out for x in ["98765", "example.com", "1234 5678", "ABCDE1234F"]
    )


def test_incremental_before_finish():
    g = Guard()
    assert (
        g.feed("Here are several useful words arriving now ")
        == "Here are several useful "
    )
    assert g.flush() == "words arriving now "


def test_bounded_unterminated_field():
    g = Guard()
    with pytest.raises(RuntimeError):
        g.feed("x" * 65537)
