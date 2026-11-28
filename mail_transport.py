"""Deliver account email through Brevo HTTPS or authenticated SMTP."""
import ctypes
import json
import os
import smtplib
import ssl
from http.client import HTTPSConnection, HTTPException
from ctypes import wintypes
from core import DATA


def windows_password(ciphertext):
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.c_void_p)]

    raw = bytes.fromhex(ciphertext)
    buffer = ctypes.create_string_buffer(raw)
    encrypted = Blob(len(raw), ctypes.cast(buffer, ctypes.c_void_p))
    clear = Blob()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(encrypted), None, None, None, None, 1, ctypes.byref(clear)):
        raise OSError('Cannot unlock SMTP credentials for this Windows user')
    try:
        return ctypes.string_at(clear.data, clear.size).decode('utf-16-le')
    finally:
        ctypes.memset(clear.data, 0, clear.size)
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(clear.data))


def send(msg):
    if os.getenv('MAIL_MODE') == 'brevo':
        payload = {
            'sender': {'name': 'Folio', 'email': os.environ['MAIL_FROM']},
            'to': [{'email': str(msg['To'])}],
            'subject': str(msg['Subject']),
            'textContent': msg.get_content(),
        }
        headers = {'api-key': os.environ['BREVO_API_KEY'], 'Content-Type': 'application/json'}
        connection = HTTPSConnection('api.brevo.com', timeout=15)
        try:
            connection.request('POST', '/v3/smtp/email', json.dumps(payload), headers)
            if connection.getresponse().status != 201:
                raise OSError('Brevo did not accept the email')
        except HTTPException as exc:
            raise OSError('Brevo connection failed') from exc
        finally:
            connection.close()
        return
    if os.getenv('SMTP_HOST'):
        host = os.environ['SMTP_HOST']
        port = int(os.getenv('SMTP_PORT', '587'))
        user = os.getenv('SMTP_USER')
        password = os.getenv('SMTP_PASSWORD')
        sender = os.environ['MAIL_FROM']
    else:
        config = json.loads((DATA / 'smtp-private.json').read_text(encoding='utf-8-sig'))
        host, port, user, sender = (config[k] for k in ('host', 'port', 'user', 'sender'))
        password = windows_password(config['encrypted'])
    msg.replace_header('From', sender)
    context = ssl.create_default_context()
    connection = smtplib.SMTP_SSL(host, port, timeout=15, context=context) if port == 465 else smtplib.SMTP(host, port, timeout=15)
    with connection as smtp:
        if port != 465:
            smtp.starttls(context=context)
        if user:
            smtp.login(user, password)
        smtp.send_message(msg)
