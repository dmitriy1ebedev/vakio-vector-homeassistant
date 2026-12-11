"""Settings for the owner's own Yandex OAuth application."""
from homeassistant.components.application_credentials import AuthorizationServer


async def async_get_authorization_server(hass):
    return AuthorizationServer(
        authorize_url="https://oauth.yandex.ru/authorize",
        token_url="https://oauth.yandex.ru/token",
    )


async def async_get_description_placeholders(hass):
    return {
        "oauth_creds_url": "https://oauth.yandex.ru/",
        "redirect_url": "https://my.home-assistant.io/redirect/oauth",
    }
