#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT_DIR}"

set -a
source "${ROOT_DIR}/.env"
set +a

logo_source_path="${ROOT_DIR}/docker/zammad-assets/prudai-logo.png"
logo_container_path="/tmp/prudai-logo.png"

read_env_file_value() {
  local file_path="$1"
  local key="$2"

  [[ -f "${file_path}" ]] || return 1

  sed -n "s/^${key}=//p" "${file_path}" | head -n 1
}

discover_mailroute_password() {
  # Zammad mailt via de centrale mailroute (Beau 02-12-2026: "Ik wil Sendgrid helemaal weg"); geen SendGrid meer.
  if [[ -n "${MAILROUTE_SMTP_PASSWORD:-}" ]]; then
    printf '%s' "${MAILROUTE_SMTP_PASSWORD}"
    return 0
  fi
  /root/bin/bao-get --raw mailroute ZAMMAD_SMTP_PASSWORD 2>/dev/null
}

ensure_secret_file() {
  local file_path="$1"

  mkdir -p "$(dirname "${file_path}")"
  chmod 700 "$(dirname "${file_path}")"

  if [[ ! -s "${file_path}" ]]; then
    python3 - <<'PY' > "${file_path}"
import secrets

print(secrets.token_urlsafe(48))
PY
  fi

  chmod 600 "${file_path}"
}

write_secret_file() {
  local file_path="$1"
  local value="$2"

  mkdir -p "$(dirname "${file_path}")"
  chmod 700 "$(dirname "${file_path}")"
  printf '%s\n' "${value}" > "${file_path}"
  chmod 600 "${file_path}"
}

wait_for_rails() {
  local attempt
  for attempt in $(seq 1 90); do
    if docker compose exec -T zammad-railsserver bash -lc 'bundle exec rails runner "puts User.count"' >/dev/null 2>&1; then
      return 0
    fi
    sleep 5
  done

  echo "Zammad railsserver did not become ready in time." >&2
  return 1
}

wait_for_rails

mailroute_smtp_password="$(discover_mailroute_password || true)"
docs_sync_service_email="${DOCS_SYNC_SERVICE_EMAIL:-docs-sync@support.prudai.com}"
autoreply_service_email="${AUTOREPLY_SERVICE_EMAIL:-ai-agent@support.prudai.com}"
autoreply_webhook_token_path="${ROOT_DIR}/secrets/autoreply-webhook.token"
prudai_chat_webhook_token_path="${ROOT_DIR}/secrets/prudai-chat-webhook.token"
prudai_chat_webhook_url="${PRUDAI_CHAT_WEBHOOK_URL:-https://api.prudai.com/support/zammad/webhook}"
mailroute_smtp_password_path="${ROOT_DIR}/secrets/mailroute-smtp.key"

ensure_secret_file "${autoreply_webhook_token_path}"
autoreply_webhook_bearer_token="$(<"${autoreply_webhook_token_path}")"
ensure_secret_file "${prudai_chat_webhook_token_path}"
prudai_chat_webhook_bearer_token="$(<"${prudai_chat_webhook_token_path}")"

rm -f "${ROOT_DIR}/secrets/sendgrid-api.key"
if [[ -n "${mailroute_smtp_password}" ]]; then
  write_secret_file "${mailroute_smtp_password_path}" "${mailroute_smtp_password}"
else
  rm -f "${mailroute_smtp_password_path}"
fi

if [[ -f "${logo_source_path}" ]]; then
  docker cp "${logo_source_path}" "$(docker compose ps -q zammad-railsserver):${logo_container_path}"
fi

echo "Configuring Zammad settings, KB roots, and sync credentials..."
raw_output="$(
  docker compose exec -T \
    -e LITELLM_MASTER_KEY="${LITELLM_MASTER_KEY}" \
    -e KC_CLIENT_ID="${KC_CLIENT_ID}" \
    -e KC_REALM="${KC_REALM}" \
    -e AUTOREPLY_SERVICE_EMAIL="${autoreply_service_email}" \
    -e AUTOREPLY_WEBHOOK_BEARER_TOKEN="${autoreply_webhook_bearer_token}" \
    -e PRUDAI_CHAT_WEBHOOK_URL="${prudai_chat_webhook_url}" \
    -e PRUDAI_CHAT_WEBHOOK_BEARER_TOKEN="${prudai_chat_webhook_bearer_token}" \
    -e PRUDAI_PLATFORM_TOKEN_ROTATE="${PRUDAI_PLATFORM_TOKEN_ROTATE:-}" \
    -e DOCS_SYNC_SERVICE_EMAIL="${docs_sync_service_email}" \
    -e MAILROUTE_SMTP_PASSWORD="${mailroute_smtp_password}" \
    -e ZAMMAD_BOOTSTRAP_ADMIN_EMAIL="${ZAMMAD_BOOTSTRAP_ADMIN_EMAIL}" \
    -e ZAMMAD_FQDN="${ZAMMAD_FQDN}" \
    -e ZAMMAD_SHARED_ORGANIZATION_IDS="${ZAMMAD_SHARED_ORGANIZATION_IDS:-}" \
    -e ZAMMAD_SUPPORT_AGENT_EMAILS="${ZAMMAD_SUPPORT_AGENT_EMAILS:-}" \
    -e AUTOREPLY_TOKEN_ROTATE="${AUTOREPLY_TOKEN_ROTATE:-}" \
    -e ZAMMAD_AI_ON_EMAIL="${ZAMMAD_AI_ON_EMAIL:-0}" \
    zammad-railsserver \
    bash -lc 'cat > /tmp/prudai-provision.rb && bundle exec rails runner /tmp/prudai-provision.rb' <<'RUBY'
require 'json'
require 'securerandom'
require 'uri'

# The matrix cannot filter on tags. Do not enable chat tickets unless the
# persistent image extension is installed in this Rails process.
raise 'Build and roll out the Prudai-chat Zammad image first.' unless defined?(PrudaiChat) && Transaction::Notification < PrudaiChat::AgentEmail && Ticket::PerformChanges::Action::NotificationEmail < PrudaiChat::AutomaticEmail
raise 'Build and roll out the Zammad image with customer e-mail in PrudaiChat.reply_condition first.' unless PrudaiChat.method(:reply_condition).parameters.include?(%i[keyreq customer_sender_id])
chat_endpoint = ENV.fetch('PRUDAI_CHAT_WEBHOOK_URL')
chat_uri = URI.parse(chat_endpoint)
raise 'PRUDAI_CHAT_WEBHOOK_URL must be HTTPS without credentials.' unless chat_uri.is_a?(URI::HTTPS) && chat_uri.host && !chat_uri.userinfo

UserInfo.current_user_id = 1

def find_locale(*codes)
  codes.flatten.compact.each do |code|
    locale = Locale.find_by(locale: code)
    return locale if locale
  end
  nil
end

def ensure_kb(title:, locale:, color_highlight:, color_header:, color_header_link:)
  existing = KnowledgeBase
    .joins(:translations)
    .find_by(knowledge_base_translations: { title: title })

  kb = existing || KnowledgeBase.new
  kb.active = true
  kb.category_layout = 'grid'
  kb.homepage_layout = 'grid'
  kb.iconset = 'FontAwesome'
  kb.color_highlight = color_highlight
  kb.color_header = color_header
  kb.color_header_link = color_header_link

  if kb.new_record?
    kb.kb_locales.build(system_locale: locale, primary: true)
    kb.save!
  else
    kb.save!
  end

  locale_record = kb.kb_locales.find_by(system_locale_id: locale.id) || kb.kb_locales.first
  translation = kb.translations.find_or_initialize_by(kb_locale_id: locale_record.id)
  translation.title = title
  translation.footer_note = 'Prudai Support'
  translation.save!

  kb
end

def ensure_persistent_api_token(user:, name:, permissions: nil, rotate: false)
  token = Token.where(action: 'api', user_id: user.id, persistent: true).find_by(name: name)
  if rotate && token
    token.destroy!
    token = nil
  end
  attributes = {
    action:     'api',
    persistent: true,
    user_id:    user.id,
    name:       name
  }
  attributes[:preferences] = { permission: permissions } if permissions.present?

  if token.nil?
    Token.create!(attributes)
  else
    token.update!(attributes.except(:action, :persistent, :user_id, :name))
    token
  end
end

def ensure_ticket_trigger(name:, action:, perform:, extra_condition: {}, article_sender_id: 2, article_type_ids: [1, 5, 11], active: true)
  trigger = Trigger.find_or_initialize_by(name: name)
  trigger.active = active
  trigger.created_by_id ||= 1
  trigger.updated_by_id = 1
  trigger.condition = {
    'ticket.action'   => { 'operator' => 'is', 'value' => action },
    'ticket.state_id' => { 'operator' => 'is not', 'value' => 4 }
  }
  trigger.condition['article.type_id'] = { 'operator' => 'is', 'value' => article_type_ids } if article_type_ids
  trigger.condition['article.sender_id'] = { 'operator' => 'is', 'value' => article_sender_id } if article_sender_id
  trigger.condition.merge!(extra_condition)
  trigger.perform = perform
  trigger.save!
  trigger
end

def agent_notification_matrix(email_updates:)
  {
    'create' => {
      'criteria' => {
        'owned_by_me'     => true,
        'owned_by_nobody' => true,
        'subscribed'      => true,
        'no'              => false
      },
      'channel' => {
        'email'  => true,
        'online' => true
      }
    },
    'update' => {
      'criteria' => {
        'owned_by_me'     => true,
        'owned_by_nobody' => true,
        'subscribed'      => true,
        'no'              => false
      },
      'channel' => {
        'email'  => email_updates,
        'online' => true
      }
    },
    'reminder_reached' => {
      'criteria' => {
        'owned_by_me'     => true,
        'owned_by_nobody' => false,
        'subscribed'      => false,
        'no'              => false
      },
      'channel' => {
        'email'  => false,
        'online' => true
      }
    },
    'escalation' => {
      'criteria' => {
        'owned_by_me'     => true,
        'owned_by_nobody' => false,
        'subscribed'      => false,
        'no'              => false
      },
      'channel' => {
        'email'  => true,
        'online' => true
      }
    }
  }
end

def apply_user_preferences(user, *, locale:, theme:, notification_matrix:)
  preferences = (user.preferences || {}).deep_stringify_keys
  preferences['locale'] = locale
  preferences['theme'] = theme
  preferences['notification_config'] ||= {}
  preferences['notification_config']['matrix'] = notification_matrix
  user.preferences = preferences
end

fqdn = ENV.fetch('ZAMMAD_FQDN')
realm = ENV.fetch('KC_REALM', 'prudai')
client_id = ENV.fetch('KC_CLIENT_ID', 'zammad-support')
litellm_master_key = ENV.fetch('LITELLM_MASTER_KEY')
docs_sync_email = ENV.fetch('DOCS_SYNC_SERVICE_EMAIL')
autoreply_email = ENV.fetch('AUTOREPLY_SERVICE_EMAIL')
autoreply_webhook_bearer_token = ENV.fetch('AUTOREPLY_WEBHOOK_BEARER_TOKEN')
bootstrap_admin_email = ENV.fetch('ZAMMAD_BOOTSTRAP_ADMIN_EMAIL')
mailroute_smtp_password = ENV.fetch('MAILROUTE_SMTP_PASSWORD', '').strip

users_group = Group.find_by!(name: 'Users')
support_group = Group.find_or_initialize_by(name: 'Support')
support_group.active = true
support_group.created_by_id ||= 1
support_group.updated_by_id = 1
support_group.save!
Tag::Item.find_or_create_by!(name: PrudaiChat::TAG)

nl_locale = find_locale('nl-nl', 'nl')
en_locale = find_locale('en-us', 'en')

raise 'Missing nl locale in Zammad seed data.' if nl_locale.nil?
raise 'Missing en locale in Zammad seed data.' if en_locale.nil?

staff_notification_matrix = agent_notification_matrix(email_updates: false)
service_notification_matrix = {
  'create'            => { 'criteria' => { 'owned_by_me' => true, 'owned_by_nobody' => true, 'subscribed' => true, 'no' => false }, 'channel' => { 'email' => false, 'online' => false } },
  'update'            => { 'criteria' => { 'owned_by_me' => true, 'owned_by_nobody' => true, 'subscribed' => true, 'no' => false }, 'channel' => { 'email' => false, 'online' => false } },
  'reminder_reached'  => { 'criteria' => { 'owned_by_me' => true, 'owned_by_nobody' => false, 'subscribed' => false, 'no' => false }, 'channel' => { 'email' => false, 'online' => false } },
  'escalation'        => { 'criteria' => { 'owned_by_me' => true, 'owned_by_nobody' => false, 'subscribed' => false, 'no' => false }, 'channel' => { 'email' => false, 'online' => false } }
}

Setting.set('fqdn', fqdn)
Setting.set('http_type', 'https')
Setting.set('organization', 'Prudai')
Setting.set('product_name', 'Prudai Support')
Setting.set('locale_default', nl_locale.locale)
Setting.set('ticket_agent_default_notifications', staff_notification_matrix)

logo_path = '/tmp/prudai-logo.png'
if File.exist?(logo_path)
  if (logo_timestamp = Service::SystemAssets::ProductLogo.store(File.binread(logo_path)))
    Setting.set('product_logo', logo_timestamp)
  end
end

Setting.set('auth_openid_connect', true)
Setting.set(
  'auth_openid_connect_credentials',
  {
    'display_name' => 'Login met Prudai',
    'identifier'   => client_id,
    'issuer'       => "https://login.prudai.com/realms/#{realm}",
    'uid_field'    => 'sub',
    'scope'        => 'openid email profile',
    'pkce'         => true
  }
)

Setting.set('ai_provider', true)
# Zammad 7.2 moved the provider settings into AI::ProviderConnection (migration
# 20260716120000 copies ai_provider_config over and destroys the setting). On 7.2.x the
# connection already exists and is left alone; on an older Zammad the setting is still set.
if Setting.exists?(name: 'ai_provider_config')
  Setting.set(
    'ai_provider_config',
    {
      'provider'   => 'custom_open_ai',
      'url'        => 'http://litellm:4000/v1',
      'token'      => litellm_master_key,
      'model'      => 'gemini-support',
      'ocr_active' => true,
      'ocr_model'  => 'gemini-support'
    }
  )
end
Setting.set('ai_assistance_ticket_summary', true)
Setting.set('ai_assistance_text_tools', true)

# ZAM-2: Zammad has no tenant primitive. An Organization with shared=true lets
# every member read every other member's tickets, and Zammad seeds that flag
# as default TRUE (db/seeds/object_manager_attributes.rb, "Shared organization").
# Prudai puts several customer companies on one instance, so the provisioning
# default is the other way round: new organizations are created unshared, and
# every existing organization is unshared unless its id is listed explicitly
# in ZAMMAD_SHARED_ORGANIZATION_IDS (comma-separated). See
# docs/security-readiness-q4-2026.md.
shared_organization_ids = ENV.fetch('ZAMMAD_SHARED_ORGANIZATION_IDS', '')
                             .split(',')
                             .map(&:strip)
                             .reject(&:empty?)
                             .map(&:to_i)

shared_attribute = ObjectManager::Attribute.get(object: 'Organization', name: 'shared')
raise 'Organization.shared attribute missing from the object manager.' if shared_attribute.nil?

shared_data_option = (shared_attribute.data_option || {}).deep_stringify_keys
if shared_data_option['default'] != false
  shared_attribute.data_option = shared_data_option.merge('default' => false)
  shared_attribute.save!
end

organizations_unshared = []
Organization.where(shared: true).where.not(id: shared_organization_ids).find_each do |organization|
  organization.update!(shared: false, updated_by_id: 1)
  organizations_unshared << organization.id
end

kb_nl = ensure_kb(
  title:             'Prudai Docs - NL',
  locale:            nl_locale,
  color_highlight:   '#345CF3',
  color_header:      '#FFFFFF',
  color_header_link: '#0F172A'
)
kb_en = ensure_kb(
  title:             'Prudai Docs - EN',
  locale:            en_locale,
  color_highlight:   '#345CF3',
  color_header:      '#FFFFFF',
  color_header_link: '#0F172A'
)

admin_role = Role.find_by!(name: 'Admin')
agent_role = Role.find_by!(name: 'Agent')

docs_sync_user = User.find_or_initialize_by(email: docs_sync_email)
docs_sync_user.login = docs_sync_email
docs_sync_user.firstname = 'Docs'
docs_sync_user.lastname = 'Sync'
docs_sync_user.active = true
docs_sync_user.created_by_id ||= 1
docs_sync_user.updated_by_id = 1
docs_sync_user.password = SecureRandom.urlsafe_base64(32) if docs_sync_user.new_record?
docs_sync_user.roles = [admin_role]
apply_user_preferences(
  docs_sync_user,
  locale: nl_locale.locale,
  theme: 'light',
  notification_matrix: service_notification_matrix
)
docs_sync_user.save!

docs_sync_token = ensure_persistent_api_token(
  user:        docs_sync_user,
  name:        'docs-sync',
  permissions: ['knowledge_base.editor']
)

autoreply_user = User.find_or_initialize_by(email: autoreply_email)
autoreply_user.login = autoreply_email
autoreply_user.firstname = 'AI'
autoreply_user.lastname = 'Agent'
autoreply_user.active = true
autoreply_user.created_by_id ||= 1
autoreply_user.updated_by_id = 1
autoreply_user.password = SecureRandom.urlsafe_base64(32) if autoreply_user.new_record?
# ZAM-1: the autoreply container ingests customer e-mail, so its service
# account is agent-only. Zammad checks a token against BOTH the token's own
# permission list and the user's role permissions (Token::Permissions), so the
# role and the list below together are the ceiling of what a leaked token can do.
autoreply_user.roles = [agent_role]
autoreply_user.group_names_access_map = { users_group.name => 'full' }
apply_user_preferences(
  autoreply_user,
  locale: nl_locale.locale,
  theme: 'light',
  notification_matrix: service_notification_matrix
)
autoreply_user.save!
raise 'autoreply service user must not hold admin permissions (ZAM-1).' if autoreply_user.permissions?('admin')

# Exactly what docker/autoreply/app.py calls, nothing more:
#   ticket.agent           GET  ticket_articles/by_ticket, GET/POST tags, PUT tickets (priority),
#                          POST ticket_articles (public reply + internal note)
#   knowledge_base.reader  POST knowledge_bases/search (flavor agent), GET knowledge_bases/:id/answers/:id
AUTOREPLY_TOKEN_PERMISSIONS = %w[ticket.agent knowledge_base.reader].freeze
autoreply_token_rotate = ENV.fetch('AUTOREPLY_TOKEN_ROTATE', '') == '1'

autoreply_token = ensure_persistent_api_token(
  user:        autoreply_user,
  name:        'autoreply-agent',
  permissions: AUTOREPLY_TOKEN_PERMISSIONS,
  rotate:      autoreply_token_rotate
)

# Zammad's ticket.agent is the minimum API permission for ticket/article/tag
# access. Group rights restrict it to Support (read/create/change) and Users (read/change:
# it only closes and annotates mail tickets there), without full/delete/overview.
# Users holds the tickets that arrive by plain mail; without rights there the platform
# could not close a handled mail ticket and the post-wachter escalated it every day
# (17-12-2026, Beau M-E84F 1A).
platform_user = User.find_or_initialize_by(login: 'prudai-platform')
platform_user.email = 'prudai-platform@support.prudai.com'
platform_user.firstname = 'Prudai'
platform_user.lastname = 'Platform'
platform_user.active = true
platform_user.created_by_id ||= 1
platform_user.updated_by_id = 1
platform_user.password = SecureRandom.urlsafe_base64(32) if platform_user.new_record?
platform_user.roles = [agent_role]
platform_user.group_names_access_map = { support_group.name => %w[read create change], users_group.name => %w[read change] }
apply_user_preferences(platform_user, locale: nl_locale.locale, theme: 'light', notification_matrix: service_notification_matrix)
platform_user.save!
raise 'prudai-platform must not hold admin permissions.' if platform_user.permissions?('admin')
unless platform_user.group_ids_access(%w[read create change overview]).sort == [support_group.id, users_group.id].sort &&
       !platform_user.group_access?(support_group, %w[full overview]) &&
       !platform_user.group_access?(users_group, %w[full overview create])
  raise 'prudai-platform inherits excessive group rights; narrow the Agent role before provisioning.'
end
platform_token = ensure_persistent_api_token(
  user: platform_user,
  name: 'prudai-platform',
  permissions: ['ticket.agent'],
  rotate: ENV.fetch('PRUDAI_PLATFORM_TOKEN_ROTATE', '') == '1'
)

staff_emails = [bootstrap_admin_email].map(&:downcase).uniq
staff_configured = []

# Colleagues who answer support without being admin (17-12-2026, Beau M-E84F 1A): Agent role
# with full rights on Users (mail tickets) and Support, set up by the same loop as the admin
# staff. Only @prudai.com addresses: customers share the users table, so a typo must not turn a
# customer into an agent. An account that holds Admin is never demoted through this list. A
# colleague without a Zammad account yet is skipped and listed; the account appears at the
# first SSO login and the next provisioning run sets the rights (docs/prudai-chat-rollout.md).
support_agent_emails = ENV.fetch('ZAMMAD_SUPPORT_AGENT_EMAILS', '').split(',').map { |email| email.strip.downcase }.reject(&:empty?).uniq - staff_emails
foreign_agent_emails = support_agent_emails.reject { |email| email.end_with?('@prudai.com') }
raise "ZAMMAD_SUPPORT_AGENT_EMAILS accepts only @prudai.com addresses: #{foreign_agent_emails.join(', ')}" unless foreign_agent_emails.empty?
support_agents_configured = []
support_agents_skipped = []

[
  [staff_emails, [admin_role, agent_role], staff_configured, nil],
  [support_agent_emails, [agent_role], support_agents_configured, support_agents_skipped]
].each do |emails, roles, configured, skipped|
  emails.each do |email|
    user = User.find_by(email: email)
    if user.nil? || (skipped && user.permissions?('admin'))
      skipped&.push(email)
      next
    end

    user.roles = roles
    user.group_names_access_map = { users_group.name => 'full', support_group.name => 'full' }
    apply_user_preferences(
      user,
      locale: nl_locale.locale,
      theme: 'light',
      notification_matrix: staff_notification_matrix
    )
    user.save!

    configured << email
  end
end

Setting.set('notification_sender', '"Prudai Support" <support@prudai.com>')

smtp_configured = false
unless mailroute_smtp_password.empty?
  # mailroute:2525 op zammad_default (intern, zonder TLS); mailroute stuurt door naar Lettermint/M365.
  Service::System::SetEmailNotificationConfiguration
    .new(
      adapter: 'smtp',
      new_configuration: {
        host:                 'mailroute',
        port:                 2525,
        user:                 'zammad',
        password:             mailroute_smtp_password,
        enable_starttls_auto: false,
        ssl_verify:           false
      }
    )
    .execute

  smtp_configured = true
end

['auto reply (on new tickets)', 'auto reply (on follow-up of tickets)'].each do |trigger_name|
  next unless (default_trigger = Trigger.find_by(name: trigger_name))

  default_trigger.active = false
  default_trigger.updated_by_id = 1
  default_trigger.save!
end

escalation_trigger_perform = {
  'notification.email' => {
    'subject'   => 'Prudai AI escalation (#{ticket.title})',
    'recipient' => ['support@prudai.com'],
    'body'      => '<div>Prudai AI escalated ticket <b>(#{config.ticket_hook}#{ticket.number})</b> for human follow-up.</div><br/><div><b>Title:</b> #{ticket.title}</div><div><b>Customer:</b> #{ticket.customer&.email}</div><div><b>Group:</b> #{ticket.group&.name}</div><div><b>Link:</b> <a href="#{config.http_type}://#{config.fqdn}/#ticket/zoom/#{ticket.id}">#{config.http_type}://#{config.fqdn}/#ticket/zoom/#{ticket.id}</a></div><br/><div>#{config.product_name}</div>'
  }
}

ticket_trigger = ensure_ticket_trigger(
  name: 'prudai notify support on ai escalation',
  action: 'create',
  perform: escalation_trigger_perform,
  active: false,
  article_sender_id: 1,
  article_type_ids: nil,
  extra_condition: {
    'article.body'      => { 'operator' => 'matches regex', 'value' => '(?im)Prudai AI support agent.*Disposition:\\s*escalate' }
  }
)

ticket_trigger_followup = ensure_ticket_trigger(
  name: 'prudai notify support on ai escalation (update)',
  action: 'update',
  perform: escalation_trigger_perform,
  active: false,
  article_sender_id: 1,
  article_type_ids: nil,
  extra_condition: {
    'article.body'      => { 'operator' => 'matches regex', 'value' => '(?im)Prudai AI support agent.*Disposition:\\s*escalate' }
  }
)

autoreply_webhook = Webhook.find_or_initialize_by(name: 'prudai bm25 docs autoreply')
autoreply_webhook.active = true
autoreply_webhook.endpoint = 'http://zammad-autoreply:8081/webhooks/zammad/new-ticket'
autoreply_webhook.http_method = 'post'
autoreply_webhook.ssl_verify = false
autoreply_webhook.customized_payload = false
autoreply_webhook.custom_payload = nil
autoreply_webhook.bearer_token = autoreply_webhook_bearer_token
autoreply_webhook.note = 'Prudai BM25-grounded automation for new tickets and customer follow-ups.'
autoreply_webhook.save!

# E-mail channel phase 1 (docs/email-channel-support.md): the AI does not answer
# e-mail articles until ZAMMAD_AI_ON_EMAIL=1. Same rule, same variable as in
# bin/provision-email-channel.sh, which also writes this condition key.
ai_on_email = ENV.fetch('ZAMMAD_AI_ON_EMAIL', '0') == '1'
ai_article_type_ids = ai_on_email ? [1, 5, 11] : [5, 11]

autoreply_trigger = ensure_ticket_trigger(
  name: 'prudai ai first response on new tickets',
  action: 'create',
  article_type_ids: ai_article_type_ids,
  perform: {
    'notification.webhook' => {
      'webhook_id' => autoreply_webhook.id
    }
  }
)

autoreply_trigger_followup = ensure_ticket_trigger(
  name: 'prudai ai follow-up on customer messages',
  action: 'update',
  article_type_ids: ai_article_type_ids,
  perform: {
    'notification.webhook' => {
      'webhook_id' => autoreply_webhook.id
    }
  }
)

# Keep all existing mail-trigger predicates (including expert OR selectors),
# but exclude chat tickets. Also cover any trigger using the autoreply webhook.
chat_excluded_trigger_ids = []
Trigger.all.each do |trigger|
  perform = (trigger.perform || {}).deep_stringify_keys
  next unless perform.key?('notification.email') || perform.dig('notification.webhook', 'webhook_id').to_s == autoreply_webhook.id.to_s

  trigger.condition = PrudaiChat.exclude((trigger.condition || {}).deep_stringify_keys)
  trigger.updated_by_id = 1
  trigger.save!
  chat_excluded_trigger_ids << trigger.id
end

chat_webhook = Webhook.find_or_initialize_by(name: 'Prudai-chat: antwoord naar de app')
chat_webhook.active = true
chat_webhook.endpoint = chat_endpoint
chat_webhook.http_method = 'post'
chat_webhook.ssl_verify = true
# platform-backend (/support/zammad/webhook) accepteert alleen {ticket_id, article_id} (strict zod-schema)
# en haalt artikel en ticket zelf op; Zammad's standaardpayload {ticket, article} gaf 400 (gemeten 10-11-2026).
chat_webhook.customized_payload = true
chat_webhook.custom_payload = %({\n  "ticket_id": "\#{ticket.id}",\n  "article_id": "\#{article.id}"\n})
chat_webhook.bearer_token = ENV.fetch('PRUDAI_CHAT_WEBHOOK_BEARER_TOKEN')
chat_webhook.note = 'Public staff replies and customer e-mail to Prudai Support chat; platform-backend owns customer mail.'
chat_webhook.save!

chat_trigger = Trigger.find_or_initialize_by(name: 'Prudai-chat: antwoord naar de app')
chat_trigger.active = true
chat_trigger.activator = 'action'
chat_trigger.execution_condition_mode = 'always'
chat_trigger.created_by_id ||= 1
chat_trigger.updated_by_id = 1
chat_trigger.condition = PrudaiChat.reply_condition(
  agent_sender_id: Ticket::Article::Sender.find_by!(name: 'Agent').id,
  customer_sender_id: Ticket::Article::Sender.find_by!(name: 'Customer').id,
  system_sender_id: Ticket::Article::Sender.find_by!(name: 'System').id,
  email_type_id: Ticket::Article::Type.find_by!(name: 'email').id,
  excluded_user_ids: [1, platform_user.id, autoreply_user.id, docs_sync_user.id]
)
chat_trigger.perform = { 'notification.webhook' => { 'webhook_id' => chat_webhook.id } }
chat_trigger.save!

puts "__RESULT__#{JSON.generate(
  kb_nl_id: kb_nl.id,
  kb_en_id: kb_en.id,
  docs_sync_token: docs_sync_token.token,
  autoreply_token: autoreply_token.token,
  platform_token: platform_token.token,
  platform_token_permissions: ['ticket.agent'],
  platform_group_access: platform_user.group_names_access_map,
  chat_trigger_id: chat_trigger.id,
  chat_webhook_id: chat_webhook.id,
  chat_excluded_trigger_ids: chat_excluded_trigger_ids,
  docs_sync_email: docs_sync_user.email,
  autoreply_email: autoreply_user.email,
  smtp_configured: smtp_configured,
  staff_configured: staff_configured,
  support_agents_configured: support_agents_configured,
  support_agents_skipped: support_agents_skipped,
  ticket_trigger_id: ticket_trigger.id,
  ticket_trigger_followup_id: ticket_trigger_followup.id,
  autoreply_trigger_id: autoreply_trigger.id,
  autoreply_trigger_followup_id: autoreply_trigger_followup.id,
  autoreply_webhook_id: autoreply_webhook.id,
  shared_organization_ids: shared_organization_ids,
  organizations_unshared: organizations_unshared,
  autoreply_token_permissions: AUTOREPLY_TOKEN_PERMISSIONS,
  autoreply_token_rotated: autoreply_token_rotate,
  autoreply_roles: autoreply_user.roles.map(&:name),
  ai_article_type_ids: ai_article_type_ids
)}"
RUBY
)"

result_json="$(printf '%s\n' "${raw_output}" | sed -n 's/^__RESULT__//p' | tail -n 1)"
if [[ -z "${result_json}" ]]; then
  echo "Failed to extract provisioning result payload." >&2
  exit 1
fi

ROOT_DIR="${ROOT_DIR}" RESULT_JSON="${result_json}" python3 - <<'PY'
import json
import os
from pathlib import Path

result = json.loads(os.environ["RESULT_JSON"])
root = Path(os.environ["ROOT_DIR"])
token_path = root / "secrets" / "docs-sync.token"
autoreply_token_path = root / "secrets" / "autoreply.token"
platform_token_path = root / "secrets" / "prudai-platform.token"
env_path = root / "docs-sync.env"

token_path.write_text(result["docs_sync_token"] + "\n", encoding="utf-8")
os.chmod(token_path, 0o600)

autoreply_token_path.write_text(result["autoreply_token"] + "\n", encoding="utf-8")
os.chmod(autoreply_token_path, 0o600)

platform_token_path.write_text(result["platform_token"] + "\n", encoding="utf-8")
os.chmod(platform_token_path, 0o600)

env_path.write_text(
    "\n".join(
        [
            "ZAMMAD_BASE_URL=https://support.prudai.com",
            "ZAMMAD_DOCS_BASE_URL=https://docs.prudai.com",
            f"ZAMMAD_DOCS_KB_NL_ID={result['kb_nl_id']}",
            f"ZAMMAD_DOCS_KB_EN_ID={result['kb_en_id']}",
            "ZAMMAD_DOCS_SYNC_TOKEN_FILE=/root/zammad/secrets/docs-sync.token",
            "",
            # Keep in step with docs-sync.env: this script rewrites that file
            # wholesale, so anything documented only there is lost on the next
            # provisioning run.
            "# Keycloak service-account for the SSO-gated docs pages.  Which pages those",
            "# are is NOT enumerated here: gated-pages.json in the docs repo is the single",
            "# source of truth and docs-sync.py reads it directly (a copy in this comment",
            "# went stale the moment 'changelog' was added).  Do NOT set the credentials here:",
            "# DOCS_KC_BOT_CLIENT_ID + DOCS_KC_BOT_CLIENT_SECRET come from OpenBao",
            "# (kv/prod/zammad/app) and are rendered into /root/zammad/.env by `bao-fetch",
            "# zammad`, which run-docs-sync.sh sources before this file.  OpenBao is the",
            "# source of truth -- never hand-edit .env, it is replaced wholesale.",
            "#",
            "# The docs gate (marketing/docs/middleware.ts) only checks that the bearer is",
            "# realm-signed and that its `azp` is in DOCS_BOT_CLIENT_IDS, which already",
            "# contains `prudai-docs-bot` -- so reuse that existing client, no new one.",
            "#",
            "# Only override the issuer if the realm ever moves:",
            "# DOCS_KC_ISSUER=https://login.prudai.com/realms/prudai",
        ]
    )
    + "\n",
    encoding="utf-8",
)
os.chmod(env_path, 0o600)

sanitized = dict(result)
sanitized.pop("docs_sync_token", None)
sanitized.pop("autoreply_token", None)
sanitized.pop("platform_token", None)
print(json.dumps(sanitized))
PY

if [[ "${PRUDAI_PROVISION_RESTART_AUTOREPLY:-1}" == '1' ]] && docker compose config --services | grep -qx 'zammad-autoreply'; then
  echo "Recreating zammad-autoreply with fresh config..."
  # --no-deps: without it compose also recreates zammad-railsserver and zammad-nginx
  # (dependencies of the autoreply), which takes support.prudai.com down (AGENTS.md).
  docker compose up -d --build --force-recreate --no-deps zammad-autoreply
fi
