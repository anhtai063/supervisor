"""Optional keyring shared by the API and setup worker."""


def load_vault_keys(env):
    value = env.get("SUPERVISOR_VAULT_KEYS", "")
    if not value.strip():
        return None

    from modules.access.infrastructure.credential_vault import Keyring

    return Keyring.from_env(value)
