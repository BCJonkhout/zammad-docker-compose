#!/usr/bin/env bash
# Sets only the condition of the trigger "Prudai-chat: antwoord naar de app", from
# docker/zammad-assets/prudai_chat.rb of THIS checkout. For a rule change without a new
# image, a restart or a full bin/provision-zammad.sh run (which recreates the autoreply).
#
#   ZAMMAD_RAILS_CONTAINER=<loose runner container> bin/update-chat-trigger.sh plan|apply
#
# Always use a loose runner container: a Rails runner inside zammad-railsserver can push
# puma over its memory limit (10-11-2026, 17-12-2026). See docs/prudai-chat-rollout.md.
# `plan` prints the current and the wanted condition and changes nothing.
set -euo pipefail

mode="${1:-}"
[[ "${mode}" == plan || "${mode}" == apply ]] || { echo "usage: ZAMMAD_RAILS_CONTAINER=<runner> $0 plan|apply" >&2; exit 2; }
container="${ZAMMAD_RAILS_CONTAINER:?set ZAMMAD_RAILS_CONTAINER to a loose runner container}"
case "${container}" in
  *-railsserver-*|*-scheduler-*|*-websocket-*) echo "Refused: ${container} serves production; start a loose runner." >&2; exit 2 ;;
esac
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

docker exec -i "${container}" bash -c 'cat > /tmp/prudai_chat_checkout.rb' < "${ROOT_DIR}/docker/zammad-assets/prudai_chat.rb"
output="$(docker exec -i -e PRUDAI_MODE="${mode}" "${container}" \
  bash -lc 'cat > /tmp/update-chat-trigger.rb && cd /opt/zammad && bundle exec rails runner /tmp/update-chat-trigger.rb' <<'RUBY'
UserInfo.current_user_id = 1
PrudaiChat.send(:remove_const, :TAG) if defined?(PrudaiChat::TAG)
load '/tmp/prudai_chat_checkout.rb'

trigger = Trigger.find_by!(name: 'Prudai-chat: antwoord naar de app')
rules = ->(node) { [node, *Array(node['conditions']).flat_map { |child| rules.call(child) }] }
before = trigger.condition.deep_stringify_keys
# The service accounts whose own articles never come back: keep exactly the list that is live.
excluded = rules.call(before).find { |rule| rule['name'] == 'article.created_by_id' }&.fetch('value')
raise 'no list of excluded accounts in the current condition' if excluded.blank?

wanted = PrudaiChat.reply_condition(
  agent_sender_id:    Ticket::Article::Sender.find_by!(name: 'Agent').id,
  customer_sender_id: Ticket::Article::Sender.find_by!(name: 'Customer').id,
  system_sender_id:   Ticket::Article::Sender.find_by!(name: 'System').id,
  email_type_id:      Ticket::Article::Type.find_by!(name: 'email').id,
  excluded_user_ids:  excluded
)
changed = JSON.generate(before) != JSON.generate(wanted)
if changed && ENV.fetch('PRUDAI_MODE') == 'apply'
  trigger.condition = wanted
  trigger.save!
  raise 'condition not stored as wanted' unless JSON.generate(trigger.reload.condition) == JSON.generate(wanted)
end
puts "__RESULT__#{JSON.generate(mode: ENV.fetch('PRUDAI_MODE'), trigger_id: trigger.id, active: trigger.active, changed: changed, before: before, wanted: wanted)}"
RUBY
)"
result="$(sed -n 's/^__RESULT__//p' <<<"${output}" | tail -n 1)"
[[ -n "${result}" ]] || { printf '%s\n' "${output}" | tail -20 >&2; echo "no result: nothing changed or the run failed" >&2; exit 1; }
python3 -m json.tool <<<"${result}"
