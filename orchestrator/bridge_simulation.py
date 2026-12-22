"""The only transport the bridge accepts: scripted answers held as plain data.

It runs no caller code, opens no connection and builds its own synthetic
credentials, so it cannot be used to reach a provider.
"""

import json
from dataclasses import dataclass


@dataclass(frozen=True)
class Response:
    status: int
    body: str


class Simulation:
    __slots__ = ("_answers", "calls")

    def __init__(self):
        self._answers, self.calls = [], []

    def on(self, method, fragment, answer):
        """Answer requests whose URL contains ``fragment``; the newest match wins.

        ``answer`` is a Response, an exception to raise, or JSON data for a 200.
        """
        if type(answer) is not Response and not isinstance(answer, Exception):
            answer = Response(200, json.dumps(answer))
        self._answers.insert(0, (method, fragment, answer))

    def request(self, method, url, token_ref, headers, body):
        headers = {**headers, "Authorization": f"Bearer synthetic-{token_ref}"}
        self.calls.append((method, url, headers, body))
        for wanted, fragment, answer in self._answers:
            if wanted == method and fragment in url:
                if isinstance(answer, Exception):
                    raise answer
                return answer
        raise AssertionError(f"unexpected simulated call {method} {url}")

    def posts(self):
        return [call for call in self.calls if call[0] == "POST"]
