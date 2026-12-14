#!/bin/sh
# Kata 0.24 resolves list by Git alias but needs an explicit project for
# short refs in show/claim. A later --project supplied by the caller wins.
if [ -n "${ASF_KATA_PROJECT:-}" ]; then
    : "${KATA_SERVER:?Shared Kata server missing; check Hub settings}"
    : "${KATA_AUTH_TOKEN:?Kata token missing; check Hub settings}"
    set -- --project "$ASF_KATA_PROJECT" "$@"
fi
exec /usr/local/bin/kata-real "$@"
