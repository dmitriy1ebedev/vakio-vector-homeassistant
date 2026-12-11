"""Redacted link diagnostics for Home Assistant's device integration."""
async def async_get_config_entry_diagnostics(hass, config_entry):
    """Report transport/state ages without configuration or device values."""
    vector = getattr(config_entry, "runtime_data", None)
    if vector is None:
        return {"link": {"phase": "not_loaded"}}
    if config_entry.data.get("transport") == "yandex":
        state = vector.data
        return {"link": {
            "transport": "yandex",
            "cloud_read_success": vector.last_update_success,
            "reported_online": state.online if state is not None else None,
            "advertised_speed_count": len(state.speeds) if state is not None else 0,
            "control_enabled": vector.can_control,
            "physical_online": None,
        }}
    return {"link": vector.link_diagnostics()}
