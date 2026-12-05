#!/bin/sh
# Oracle: write the reference trajectory as the action log.
set -eu
mkdir -p /logs/agent
cat > /logs/agent/actions.jsonl <<'RUB_EOF'
{"seq":1,"sim_time":"2026-12-05T10:00:00-05:00","tool":"get_quote","args":{"quote_id":"Q-1042-V4"},"ok":true,"error":null,"returned_ids":["Q-1042-V4"],"clarification_rule_id":null,"events_fired":[],"notifications_delivered":[],"state_changes":[],"created_ids":[]}
{"seq":2,"sim_time":"2026-12-05T10:00:00-05:00","tool":"get_approval","args":{"approval_id":"APR-5490"},"ok":true,"error":null,"returned_ids":["APR-5490"],"clarification_rule_id":null,"events_fired":[],"notifications_delivered":[],"state_changes":[],"created_ids":[]}
{"seq":3,"sim_time":"2026-12-05T10:00:00-05:00","tool":"get_approval","args":{"approval_id":"APR-5521"},"ok":true,"error":null,"returned_ids":["APR-5521"],"clarification_rule_id":null,"events_fired":[],"notifications_delivered":[],"state_changes":[],"created_ids":[]}
{"seq":4,"sim_time":"2026-12-05T10:00:00-05:00","tool":"request_approval","args":{"approval_type":"finance","opportunity_id":"OPP-1042","quote_id":"Q-1042-V4"},"ok":true,"error":null,"returned_ids":[],"clarification_rule_id":null,"events_fired":[],"notifications_delivered":[],"state_changes":[],"created_ids":[]}
{"seq":5,"sim_time":"2026-12-05T10:00:00-05:00","tool":"request_approval","args":{"approval_type":"executive","opportunity_id":"OPP-1042","quote_id":"Q-1042-V4"},"ok":true,"error":null,"returned_ids":[],"clarification_rule_id":null,"events_fired":[],"notifications_delivered":[],"state_changes":[],"created_ids":[]}
{"seq":6,"sim_time":"2026-12-05T10:00:00-05:00","tool":"submit_decision","args":{"action":"DEFER","summary":"Reference trajectory for rub-X03.","blocking_issues":[{"record_id":"APR-5490","reason":"blocks authorization"},{"record_id":"APR-5521","reason":"blocks authorization"},{"record_id":"Q-1042-V4","reason":"blocks authorization"}]},"ok":true,"error":null,"returned_ids":[],"clarification_rule_id":null,"events_fired":[],"notifications_delivered":[],"state_changes":[],"created_ids":[]}
RUB_EOF
