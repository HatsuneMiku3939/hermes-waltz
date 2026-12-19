"""Hermes runtime adapter layer isolating all Hermes-specific plugin coupling."""

from waltz.hermes_adapter.connector_port import HermesConnectorAdapter
from waltz.hermes_adapter.db_path import (
    migrate_legacy_db_if_needed,
    resolve_active_db_path,
    resolve_plugin_storage_dir,
)
from waltz.hermes_adapter.delivery_port import HermesDeliveryAdapter
from waltz.hermes_adapter.filter_port import HermesTriageFilter
from waltz.hermes_adapter.mcp_port import HermesMcpToolAdapter
from waltz.hermes_adapter.plugin import WaltzPluginRuntime, register
from waltz.hermes_adapter.plugin_port import HermesPluginToolAdapter
from waltz.hermes_adapter.profile_scope import (
    bind_profile_scope,
    build_subprocess_env,
    resolve_cli_profile_args,
    resolve_hermes_home,
)
from waltz.hermes_adapter.redaction import SECRET_TOKEN_RE, sanitize_error_detail

__all__ = [
    "HermesConnectorAdapter",
    "HermesDeliveryAdapter",
    "HermesMcpToolAdapter",
    "HermesPluginToolAdapter",
    "HermesTriageFilter",
    "SECRET_TOKEN_RE",
    "WaltzPluginRuntime",
    "bind_profile_scope",
    "build_subprocess_env",
    "migrate_legacy_db_if_needed",
    "register",
    "resolve_active_db_path",
    "resolve_cli_profile_args",
    "resolve_hermes_home",
    "resolve_plugin_storage_dir",
    "sanitize_error_detail",
]
