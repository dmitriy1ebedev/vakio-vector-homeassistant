"""Redacted link diagnostics for Home Assistant's device integration."""
async def async_get_config_entry_diagnostics(hass, config_entry):
    """Report transport/state ages without configuration or device values."""
    vector = getattr(config_entry, "runtime_data", None)
    if vector is None:
        return {"link": {"phase": "not_loaded"}}
    return {"link": vector.link_diagnostics()}
