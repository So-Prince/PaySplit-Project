import phonenumbers
from phonenumbers import NumberParseException


class PhoneNumberValidationError(ValueError):
    """Raised when a phone number is invalid for the selected country."""


def normalize_phone_number(phone_number: str, country_code: str) -> str:
    """
    Validate a phone number against an ISO alpha-2 country code
    and return it in E.164 format.
    """
    region = country_code.strip().upper()

    if len(region) != 2 or not region.isalpha():
        raise PhoneNumberValidationError("Select a valid two-letter country code.")

    try:
        parsed = phonenumbers.parse(phone_number, region)
    except NumberParseException as exc:
        raise PhoneNumberValidationError(
            "Enter a valid phone number for the selected country."
        ) from exc

    if not phonenumbers.is_possible_number(parsed):
        raise PhoneNumberValidationError(
            "The phone number length is not valid for the selected country."
        )

    if not phonenumbers.is_valid_number(parsed):
        raise PhoneNumberValidationError(
            "Enter a valid phone number for the selected country."
        )

    if phonenumbers.region_code_for_number(parsed) != region:
        raise PhoneNumberValidationError(
            "The phone number does not match the selected country."
        )

    return phonenumbers.format_number(
        parsed, phonenumbers.PhoneNumberFormat.E164
    )
