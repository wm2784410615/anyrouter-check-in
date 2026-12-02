import json

from utils.config import AppConfig, ProviderConfig, load_accounts_config


def test_builtin_provider_profile_persistence_defaults(monkeypatch):
	monkeypatch.delenv('PROVIDERS', raising=False)

	config = AppConfig.load_from_env()

	assert config.providers['anyrouter'].persist_profile is True
	assert config.providers['agentrouter'].persist_profile is False


def test_provider_profile_persistence_can_override_builtin(monkeypatch):
	monkeypatch.setenv(
		'PROVIDERS',
		json.dumps(
			{
				'anyrouter': {'domain': 'https://anyrouter.top', 'persist_profile': False},
				'agentrouter': {'domain': 'https://agentrouter.org', 'persist_profile': True},
			}
		),
	)

	config = AppConfig.load_from_env()

	assert config.providers['anyrouter'].persist_profile is False
	assert config.providers['agentrouter'].persist_profile is True


def test_custom_provider_profile_persistence_defaults_to_false(monkeypatch):
	monkeypatch.setenv('PROVIDERS', json.dumps({'custom': {'domain': 'https://custom.example.com'}}))

	config = AppConfig.load_from_env()

	assert config.providers['custom'].persist_profile is False


def test_provider_from_dict_inherits_profile_persistence_from_defaults():
	defaults = ProviderConfig(name='custom', domain='https://old.example.com', persist_profile=True)

	provider = ProviderConfig.from_dict(
		'custom',
		{'domain': 'https://new.example.com'},
		defaults=defaults,
	)

	assert provider.persist_profile is True


def test_anyrouter_new_api_defaults_and_domain_override(monkeypatch):
	"""仅覆盖 AnyRouter 域名时，仍继承新版登录、签到与刷新接口。"""
	monkeypatch.setenv('PROVIDERS', json.dumps({'anyrouter': {'domain': 'https://mirror.example.com'}}))
	config = AppConfig.load_from_env()
	provider = config.providers['anyrouter']
	assert provider.login_path == '/sign-in'
	assert provider.sign_in_path == '/api/user/checkin'
	assert provider.auth_refresh_path == '/api/user/auth/refresh'
	assert config.providers['agentrouter'].sign_in_path is None
	assert config.providers['agentrouter'].auth_refresh_path is None
	assert ProviderConfig(name='legacy', domain='https://legacy.example.com').auth_refresh_path is None


def test_refresh_cookie_accounts_do_not_require_user_id(monkeypatch):
	"""两个 LinuxDO 账号仅提供新版刷新 Cookie，配置解析即可通过。"""
	monkeypatch.setenv(
		'ANYROUTER_ACCOUNTS',
		json.dumps(
			[
				{'name': '账号一', 'cookies': {'new_api_refresh': 'first'}},
				{'name': '账号二', 'provider': 'anyrouter', 'cookies': {'new_api_refresh': 'second'}},
			]
		),
	)
	accounts = load_accounts_config()
	assert accounts is not None and len(accounts) == 2
	assert all(account.api_user is None for account in accounts)
