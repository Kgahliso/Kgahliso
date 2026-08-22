"""POPIA redaction. These are the safeguards we describe to clients in a
security review, so they need to actually hold."""

from app.redaction import redact


def test_redacts_sa_id_number():
    result = redact("My ID is 8501015800085, please check")
    assert "8501015800085" not in result.text
    assert "[SA_ID]" in result.text
    assert result.counts["SA_ID"] == 1


def test_redacts_msisdn_in_both_local_and_international_form():
    result = redact("Call 082 123 4567 or +27 82 555 1234")
    assert result.counts["PHONE"] == 2
    assert "082" not in result.text


def test_redacts_email():
    assert "[EMAIL]" in redact("mail thabo@example.co.za").text


def test_redacts_bank_account_only_with_a_cue_word():
    redacted = redact("Pay into account number 62012345678").text
    assert "62012345678" not in redacted
    # An invoice reference of similar shape must survive — over-redaction breaks
    # the agents' ability to talk about the client's own documents.
    assert "INV-2026-0041" in redact("Invoice INV-2026-0041 for R12 500").text


def test_redacts_luhn_valid_card_but_leaves_other_digit_runs():
    result = redact("Card 4111 1111 1111 1111 declined. Ref 4111111111111112")
    assert "[CARD]" in result.text
    assert "4111111111111112" in result.text  # fails Luhn, so it is a reference


def test_card_redaction_does_not_swallow_the_following_space():
    assert "[CARD] was declined" in redact("Card 4111 1111 1111 1111 was declined").text


def test_vat_number_can_be_kept_when_the_agent_legitimately_needs_it():
    text = "Our VAT number is 4123456789"
    assert "[VAT_NUMBER]" in redact(text).text
    assert "4123456789" in redact(text, keep_vat=True).text


def test_empty_input_is_safe():
    assert redact("").text == ""
    assert not redact("nothing sensitive here").redacted_anything
