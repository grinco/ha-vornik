"""Every way the sign-in dialog ends has a text.

Found in the second HACS review (hacs/default#17385, 2026-12-29): signing in again ended with the
bare text "reauth_successful". Most of Home Assistant's own OAuth endings had no text either.
"""

import inspect
import json
from pathlib import Path
import re

from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_entry_oauth2_flow
from homeassistant.helpers.translation import async_get_translations

from custom_components.vornik.const import DOMAIN

COMPONENT = Path(__file__).parent.parent / "custom_components" / DOMAIN


async def test_every_ending_of_the_dialog_has_a_text(hass: HomeAssistant) -> None:
    # Read from Home Assistant's source, so a reason a later version adds turns this red.
    source = inspect.getsource(config_entry_oauth2_flow.AbstractOAuth2FlowHandler)
    reasons = set(re.findall(r'reason="(\w+)"', source))
    assert {"oauth_failed", "user_rejected_authorize"} <= reasons  # the pattern still matches
    # Home Assistant's defaults in _async_abort_entries_match and async_update_and_abort.
    reasons |= {"already_configured", "reauth_successful"}
    texts = await async_get_translations(hass, "en", "config", [DOMAIN])
    prefix = f"component.{DOMAIN}.config.abort."
    assert sorted(r for r in reasons if not texts.get(prefix + r)) == []
    # A name Home Assistant does not pass would show as bare "{name}".
    used = {r: set(re.findall(r"{(\w+)}", texts[prefix + r])) for r in reasons}
    assert {r: names for r, names in used.items() if names} == {
        "user_rejected_authorize": {"error"}, "no_url_available": {"docs_url"},
    }


def test_the_english_texts_are_the_source_texts() -> None:
    """A custom integration is served translations/en.json; hassfest reads strings.json."""
    assert json.loads((COMPONENT / "translations" / "en.json").read_text()) == json.loads(
        (COMPONENT / "strings.json").read_text()
    )
