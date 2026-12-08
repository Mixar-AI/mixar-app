# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later


def refresh_after_401(response, headers, refresh):
    try:
        body = response.json()
    except ValueError:
        body = None
    detail = body.get("detail", body) if isinstance(body, dict) else None
    message = detail.get("message") if isinstance(detail, dict) else detail
    bearer = headers.get("Authorization", "")
    if message != "Token has been revoked" or not bearer.startswith("Bearer "):
        return refresh()

    result = refresh(rejected_token=bearer[7:])
    if not result.get("success") and result.get("retryable") is False:
        from ...space_mixie_chat.ui.operators.auth_ops import recover_session
        recover_session()
    return result
