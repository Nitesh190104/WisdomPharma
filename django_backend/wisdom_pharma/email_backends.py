"""Custom Django email backend using Brevo's HTTPS Transactional Email API."""

import json
import logging
from email.utils import parseaddr
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.mail.backends.base import BaseEmailBackend

logger = logging.getLogger(__name__)

BREVO_API_URL = 'https://api.brevo.com/v3/smtp/email'


def _format_recipient(address: str) -> dict | None:
    """Convert an email address string into a Brevo recipient object."""
    name, email = parseaddr(address or '')
    if not email:
        return None
    recipient = {'email': email}
    if name:
        recipient['name'] = name
    return recipient


class BrevoEmailBackend(BaseEmailBackend):
    """Send emails over HTTPS via Brevo API v3 instead of blocked SMTP ports."""

    def __init__(self, fail_silently=False, **kwargs):
        super().__init__(fail_silently=fail_silently, **kwargs)
        self.api_key = getattr(settings, 'BREVO_API_KEY', '') or ''
        self.sender_name = getattr(settings, 'BREVO_SENDER_NAME', 'Wisdom Pharma') or 'Wisdom Pharma'
        self.timeout = getattr(settings, 'EMAIL_TIMEOUT', 15) or 15

    def send_messages(self, email_messages):
        """Deliver one or more Django EmailMessage objects through Brevo."""
        if not email_messages:
            return 0

        if not self.api_key:
            error = ValueError('BREVO_API_KEY is not configured.')
            if self.fail_silently:
                logger.warning('BrevoEmailBackend skipped send: %s', error)
                return 0
            raise error

        sent_count = 0
        for message in email_messages:
            if self._send_single(message):
                sent_count += 1
        return sent_count

    def _send_single(self, message) -> bool:
        """Serialize and POST a single EmailMessage to Brevo."""
        from_name, from_email = parseaddr(message.from_email or settings.DEFAULT_FROM_EMAIL)
        if not from_email:
            raise ValueError('Sender email address is missing.')

        to_list = [r for r in (_format_recipient(addr) for addr in (message.to or [])) if r]
        if not to_list:
            return False

        payload = {
            'sender': {
                'email': from_email,
                'name': from_name or self.sender_name,
            },
            'to': to_list,
            'subject': str(message.subject or ''),
        }

        cc_list = [r for r in (_format_recipient(addr) for addr in (message.cc or [])) if r]
        if cc_list:
            payload['cc'] = cc_list

        bcc_list = [r for r in (_format_recipient(addr) for addr in (message.bcc or [])) if r]
        if bcc_list:
            payload['bcc'] = bcc_list

        if message.reply_to:
            reply_to = _format_recipient(message.reply_to[0])
            if reply_to:
                payload['replyTo'] = reply_to

        if getattr(message, 'content_subtype', 'plain') == 'html':
            payload['htmlContent'] = str(message.body or '')
        else:
            payload['textContent'] = str(message.body or '')

        for alt_content, mimetype in getattr(message, 'alternatives', []) or []:
            if mimetype == 'text/html' and alt_content:
                payload['htmlContent'] = str(alt_content)

        if not payload.get('textContent') and not payload.get('htmlContent'):
            payload['textContent'] = ' '

        req = Request(
            BREVO_API_URL,
            data=json.dumps(payload).encode('utf-8'),
            headers={
                'api-key': self.api_key,
                'Content-Type': 'application/json',
                'Accept': 'application/json',
                'User-Agent': 'WisdomPharma-Django/1.0',
            },
            method='POST',
        )

        try:
            with urlopen(req, timeout=self.timeout) as resp:
                if 200 <= resp.status < 300:
                    return True
                body = resp.read().decode('utf-8', errors='replace')
                raise RuntimeError(f'Brevo API returned status {resp.status}: {body}')
        except HTTPError as exc:
            err_body = exc.read().decode('utf-8', errors='replace')
            logger.error('Brevo API HTTP %s error: %s', exc.code, err_body)
            if self.fail_silently:
                return False
            raise RuntimeError(f'Brevo API error ({exc.code}): {err_body}') from exc
        except (URLError, Exception) as exc:
            logger.error('Brevo email delivery error: %s', exc)
            if self.fail_silently:
                return False
            raise
