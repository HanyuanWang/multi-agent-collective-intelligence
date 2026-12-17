"""Break local provider-lock retry phases without weakening source cooldowns."""
import random


def provider_wait_delay(error, minimum_delay):
    # No transport starts on provider_busy. A small positive-only jitter stops
    # independent workers repeatedly competing on an identical 15s phase.
    # Actual HTTP errors and authoritative rate-limit deadlines are unchanged.
    if getattr(error, 'code', None) != 'provider_busy':
        return minimum_delay
    lower=max(minimum_delay,float(getattr(error,'retry_after',0) or 0))
    return lower+random.uniform(0.0,3.1)
