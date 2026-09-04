---
name: Bug report
about: Something behaves contrary to the documented contract
labels: bug
---

**What happened?**

<!-- Observed behavior. Do NOT paste API keys, authorization headers, or
     anyone's submitted text. Error envelopes (the JSON `error` object) are
     fine and helpful. -->

**What did you expect?**

**Request that triggered it** (method, endpoint, sanitized body shape — no text content):

```
POST /v1/grammar/check
```

**Response envelope** (the JSON `error` object, plus `x-request-id` if available):

**Environment** (local `make run`, docker compose, other):

**Screenshots/extra context**
