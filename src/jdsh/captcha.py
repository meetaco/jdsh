"""Pending captchas. JDownloader only lists them while a solver keeps them open."""

import base64
import binascii
import os
import re

from .errors import ServiceError, require_accepted


def list_captchas(device):
    jobs = device.action("/captcha/list", [])
    if not isinstance(jobs, list) or not all(isinstance(job, dict) for job in jobs):
        raise ServiceError("JDownloader returned an invalid captcha list")
    return jobs


def save_captcha_image(device, captcha_id, path):
    """Write the captcha image to a new file; an existing file is never replaced."""
    data = device.action("/captcha/get", [captcha_id])
    header, _, encoded = data.partition(",") if isinstance(data, str) else ("", "", "")
    # The type is echoed to the terminal, so accept only a plain media type.
    match = re.fullmatch(r"data:(image/[A-Za-z0-9.+-]+);base64", header)
    if match is None:
        raise ServiceError("This captcha has no image; solve it in JDownloader or skip it")
    try:
        image = base64.b64decode("".join(encoded.split()), validate=True)
    except (binascii.Error, ValueError) as error:
        raise ServiceError("JDownloader returned a damaged captcha image") from error
    if not image:
        raise ServiceError("JDownloader returned an empty captcha image")
    try:
        stream = open(path, "xb")
        try:
            with stream:
                stream.write(image)
        except OSError:
            os.unlink(path)  # Ours: a partial file would block the next attempt.
            raise
    except OSError as error:
        raise ServiceError(f"Cannot write captcha image: {error}") from error
    return match.group(1)


def solve_captcha(device, captcha_id, solution):
    require_accepted(device.action("/captcha/solve", [captcha_id, solution]), "captcha answer")


def skip_captcha(device, captcha_id):
    require_accepted(device.action("/captcha/skip", [captcha_id, "SINGLE"]), "captcha skip")
