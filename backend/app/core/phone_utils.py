import phonenumbers
from phonenumbers import geocoder


def extract_country_from_phone(raw_phone: str | None) -> tuple[str | None, str]:
    """
    Derive ISO alpha-2 country code (e.g. "IN") and English country name
    (e.g. "India") from a raw WhatsApp phone number. Never returns dialing codes.
    """
    if not raw_phone or not isinstance(raw_phone, str):
        return None, "Unknown"

    cleaned = raw_phone.strip()
    if not cleaned:
        return None, "Unknown"

    candidate = cleaned if cleaned.startswith("+") else f"+{cleaned}"
    try:
        parsed = phonenumbers.parse(candidate, None)
        if not phonenumbers.is_possible_number(parsed):
            return None, "Unknown"
        region_code = phonenumbers.region_code_for_number(parsed)
        if not region_code and parsed.country_code:
            fallback_region = phonenumbers.region_code_for_country_code(parsed.country_code)
            if fallback_region and fallback_region not in ("ZZ", "001"):
                region_code = fallback_region

        country_name = geocoder.country_name_for_number(parsed, "en") or ""
        if not country_name and region_code:
            example = phonenumbers.example_number(region_code)
            if example:
                country_name = geocoder.country_name_for_number(example, "en") or ""
        if not country_name and region_code:
            country_name = region_code
        return region_code or None, country_name or "Unknown"
    except phonenumbers.NumberParseException:
        return None, "Unknown"
