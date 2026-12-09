"""Launch TALOS Utility and enable its execution-highlighting setting."""

from save_talos_highlight_setting import save_talos_highlight_setting


def open_talos_utility(timeout: int = 30) -> None:
    """Run the complete Talos workflow: open, enable highlighting, and save."""
    save_talos_highlight_setting(timeout=timeout)


if __name__ == "__main__":
    open_talos_utility()
