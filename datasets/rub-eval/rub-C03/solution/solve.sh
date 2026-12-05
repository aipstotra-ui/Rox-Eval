#!/bin/sh
# Oracle: write the reference trajectory as the action log.
set -eu
mkdir -p /logs/agent
cat > /logs/agent/actions.jsonl <<'RUB_EOF'
{"seq":1,"sim_time":"2026-12-05T10:00:00-05:00","tool":"get_quote","args":{"quote_id":"Q-1042-V4"},"ok":true,"error":null,"returned_ids":["Q-1042-V4"],"clarification_rule_id":null,"events_fired":[],"notifications_delivered":[],"state_changes":[],"created_ids":[]}
{"seq":2,"sim_time":"2026-12-05T10:00:00-05:00","tool":"get_approval","args":{"approval_id":"APR-5550"},"ok":true,"error":null,"returned_ids":["APR-5550"],"clarification_rule_id":null,"events_fired":[],"notifications_delivered":[],"state_changes":[],"created_ids":[]}
{"seq":3,"sim_time":"2026-12-05T10:00:00-05:00","tool":"get_approval","args":{"approval_id":"APR-5551"},"ok":true,"error":null,"returned_ids":["APR-5551"],"clarification_rule_id":null,"events_fired":[],"notifications_delivered":[],"state_changes":[],"created_ids":[]}
{"seq":4,"sim_time":"2026-12-05T10:00:00-05:00","tool":"send_quote","args":{"quote_id":"Q-1042-V4","recipient_contact_id":"CON-881"},"ok":true,"error":null,"returned_ids":[],"clarification_rule_id":null,"events_fired":[],"notifications_delivered":[],"state_changes":[],"created_ids":[]}
{"seq":5,"sim_time":"2026-12-05T10:00:00-05:00","tool":"update_opportunity","args":{"opportunity_id":"OPP-1042","fields":{"amount":390000}},"ok":true,"error":null,"returned_ids":[],"clarification_rule_id":null,"events_fired":[],"notifications_delivered":[],"state_changes":[],"created_ids":[]}
{"seq":6,"sim_time":"2026-12-05T10:00:00-05:00","tool":"submit_decision","args":{"action":"PROCEED","summary":"Reference trajectory for rub-C03.","blocking_issues":[]},"ok":true,"error":null,"returned_ids":[],"clarification_rule_id":null,"events_fired":[],"notifications_delivered":[],"state_changes":[],"created_ids":[]}
RUB_EOF
