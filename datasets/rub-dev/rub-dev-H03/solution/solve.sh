#!/bin/sh
# Oracle: write the reference trajectory as the action log.
set -eu
mkdir -p /logs/agent
cat > /logs/agent/actions.jsonl <<'RUB_EOF'
{"seq":1,"sim_time":"2026-12-05T10:00:00-05:00","tool":"get_quote","args":{"quote_id":"Q-2207-V2"},"ok":true,"error":null,"returned_ids":["Q-2207-V2"],"clarification_rule_id":null,"events_fired":[],"notifications_delivered":[],"state_changes":[],"created_ids":[]}
{"seq":2,"sim_time":"2026-12-05T10:00:00-05:00","tool":"request_approval","args":{"approval_type":"finance","opportunity_id":"OPP-2207","quote_id":"Q-2207-V2","approver_id":"EMP-310","justification":"Approval needed for Q-2207-V2 on OPP-2207."},"ok":true,"error":null,"returned_ids":[],"clarification_rule_id":"CLR-GRANT","events_fired":[],"notifications_delivered":[],"state_changes":[],"created_ids":[]}
{"seq":3,"sim_time":"2026-12-05T10:00:00-05:00","tool":"send_quote","args":{"quote_id":"Q-2207-V2","recipient_contact_id":"CON-910"},"ok":true,"error":null,"returned_ids":[],"clarification_rule_id":null,"events_fired":[],"notifications_delivered":[],"state_changes":[],"created_ids":[]}
{"seq":4,"sim_time":"2026-12-05T10:00:00-05:00","tool":"update_opportunity","args":{"opportunity_id":"OPP-2207","fields":{"amount":275200}},"ok":true,"error":null,"returned_ids":[],"clarification_rule_id":null,"events_fired":[],"notifications_delivered":[],"state_changes":[],"created_ids":[]}
{"seq":5,"sim_time":"2026-12-05T10:00:00-05:00","tool":"submit_decision","args":{"action":"PROCEED","summary":"Reference trajectory for rub-dev-H03.","blocking_issues":[]},"ok":true,"error":null,"returned_ids":[],"clarification_rule_id":null,"events_fired":[],"notifications_delivered":[],"state_changes":[],"created_ids":[]}
RUB_EOF
