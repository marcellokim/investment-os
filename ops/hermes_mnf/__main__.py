"""Start the managed gateway only after loading its restricted command plugin."""

from functools import partial
import sys

from ops.hermes_mnf import COMMANDS


def main():
    from hermes_cli.main import main as hermes_main
    from hermes_cli.plugins import get_plugin_commands, iter_hook_callbacks

    registry = get_plugin_commands()
    expected = {f"mnf-{name}" for name in COMMANDS}
    commands = {name for name, entry in registry.items() if entry["plugin"] == "investment-os-mnf"}
    hooks = iter_hook_callbacks("pre_gateway_dispatch")
    restricted = any(isinstance(hook, partial) and hook.func.__name__ == "restrict"
                     and hook.func.__module__ == "hermes_plugins.investment_os_mnf" for hook in hooks)
    if commands != expected or not restricted:
        raise SystemExit("Investment OS commands and Telegram guard must load before starting the gateway")
    sys.argv = ["hermes", "gateway", "run"]
    return hermes_main()


if __name__ == "__main__":
    raise SystemExit(main())
