Card authorization timeouts, approval rate drop and issuer link latency usually follow a gateway or issuer connectivity change.

ACTION: Roll back the most recent card gateway configuration change and fail over traffic to the secondary issuer link.

Past incident: a gateway timeout setting of 3000ms caused retry storms. Rollback restored approvals within 10 minutes.
