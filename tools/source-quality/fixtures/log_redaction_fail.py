import structlog

log = structlog.get_logger()


def handler(token, api_key, user):
    log.info("auth.ok", token=token)
    log.warning(f"calling with {api_key}")
    log.error("bad", password=user.password)
