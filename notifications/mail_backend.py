from email.utils import formataddr, parseaddr

from django.conf import settings
from django.core.mail import get_connection
from django.core.mail.backends.base import BaseEmailBackend
from django.core.mail.backends.smtp import EmailBackend as SMTPBackend

from .models import EmailSettings


def sender_headers(config):
    sender = settings.DEFAULT_FROM_EMAIL
    if not config:
        return {'from_email': sender}
    if config.from_name or config.from_email:
        name, address = parseaddr(sender)
        sender = formataddr((config.from_name or name, config.from_email or address))
    return {'from_email': sender, 'reply_to': [config.reply_to] if config.reply_to else []}


class EmailBackend(BaseEmailBackend):
    def send_messages(self, email_messages):
        if not email_messages:
            return 0
        config = EmailSettings.current()
        if not config or not config.smtp_host:
            backend = get_connection(settings.EMAIL_FALLBACK_BACKEND, fail_silently=self.fail_silently)
        else:
            backend = SMTPBackend(
                host=config.smtp_host, port=config.smtp_port,
                username=config.smtp_username,
                password=config.smtp_password.reveal() if config.smtp_password else '',
                use_tls=config.use_tls, use_ssl=config.use_ssl, timeout=config.timeout,
                fail_silently=self.fail_silently,
            )
            headers = sender_headers(config)
            for message in email_messages:
                if message.from_email == settings.DEFAULT_FROM_EMAIL:
                    message.from_email = headers['from_email']
                if config.reply_to and not message.reply_to:
                    message.reply_to = [config.reply_to]
        return backend.send_messages(email_messages)
