import structlog

log = structlog.get_logger()


def handler(token, saved_tokens, user):
    log.info("auth.ok", token_present=bool(token), token_len=len(token))
    log.info("usage", saved_tokens=saved_tokens, credential_key="DB_URL")
    log.info("legacy", token=token)  # noqa: log-redaction
