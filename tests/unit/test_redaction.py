import pytest

from app.guardrails.stream_redaction import Guard, redact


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


def test_hindi_digits():
    assert redact("मोबाइल ९८७६५ ४३२१०") == "मोबाइल [PHONE]"


def test_hindi():
    assert (
        redact("आधार १२३४ ५६७८ ९०१२ और फोन +९१ ९८७६५४३२१०")
        == "आधार [AADHAAR] और फोन [PHONE]"
    )


def test_redaction():
    assert (
        redact("9876543210 abc@example.com ABCDE1234F 1234 5678 9012")
        == "[PHONE] [EMAIL] [PAN] [AADHAAR]"
    )


def test_grouped_phone_numbers_across_stream_boundaries():
    from app.guardrails.stream_redaction import Guard, redact

    for phone in ("987-654-3210", "+91 987 654 3210", "9876 543 210"):
        message = f"Call {phone} for an update today"
        expected = "Call [PHONE] for an update today"
        assert redact(message) == expected
        guard = Guard()
        assert "".join(guard.feed(c) for c in message) + guard.flush() == expected


@pytest.mark.parametrize("identifier, tag", [
    ("मोबाइल नंबर: नौ आठ सात छह पाँच चार तीन दो एक शून्य", "PHONE"),
    ("आधार नंबर: एक दो तीन चार पाँच छह सात आठ नौ शून्य एक दो", "AADHAAR"),
    ("उदाहरण@परीक्षा.भारत", "EMAIL"),
])
def test_hindi_extended(identifier, tag):
    message = "कृपया " + identifier + " का उपयोग यहाँ कभी नहीं करें धन्यवाद"
    expected = "कृपया [" + tag + "] का उपयोग यहाँ कभी नहीं करें धन्यवाद"
    assert redact(message) == expected
    guard = Guard()
    assert "".join(guard.feed(c) for c in message) + guard.flush() == expected
