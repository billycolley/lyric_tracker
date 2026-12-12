import signal


def main():
    from .app import App
    signal.signal(signal.SIGINT, signal.SIG_DFL)  # Ctrl+C in the terminal quits
    App().run()


if __name__ == "__main__":
    main()
