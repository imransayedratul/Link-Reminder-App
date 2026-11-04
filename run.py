"""Link Reminder entry point.

  python run.py            web app + background scheduler (single process, the simple setup)
  python run.py web        web app only (run the scheduler separately)
  python run.py scheduler  scheduler only (long-running worker)
  python run.py tick       run one scheduler pass and exit (for cron / scheduled jobs)
"""
import json
import logging
import sys

from linkreminder import config, db, scheduler


def main():
    config.setup_logging()
    db.init_db()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "serve"
    if cmd == "tick":
        print(json.dumps(scheduler.tick()))
        return
    if cmd == "scheduler":
        scheduler.run_forever()
        return
    if cmd not in ("serve", "web"):
        sys.exit(__doc__)
    from waitress import serve
    from linkreminder.app import create_app

    if cmd == "serve" and config.RUN_SCHEDULER:
        scheduler.start()
    if not config.APP_PASSWORD and config.HOST not in ("127.0.0.1", "localhost"):
        # Publicly reachable without a password would let anyone read reminders and send email as you.
        sys.exit(f"Refusing to start: APP_PASSWORD is empty while listening on {config.HOST}. "
                 "Set APP_PASSWORD (in your hosting provider's environment settings) and start again.")
    logging.getLogger("linkreminder").info("Link Reminder running at %s (listening on %s:%s)", config.APP_BASE_URL, config.HOST, config.PORT)
    # listen= binds every address the host resolves to (IPv4 and IPv6 for "localhost").
    serve(create_app(), listen=f"{config.HOST}:{config.PORT}", threads=8)


if __name__ == "__main__":
    main()
