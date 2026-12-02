import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest

import checkin as checkin_module

project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from checkin import execute_check_in, generate_balance_hash, prepare_cookies, run_check_in_requests
from utils.config import AccountConfig, AppConfig, ProviderConfig


def test_balance_hash_changes_when_quota_changes():
	before = {'account_1': {'quota': 100.0, 'used': 20.0}}
	after = {'account_1': {'quota': 125.0, 'used': 20.0}}

	assert generate_balance_hash(before) != generate_balance_hash(after)


def test_balance_hash_changes_when_used_quota_changes():
	before = {'account_1': {'quota': 100.0, 'used': 20.0}}
	after = {'account_1': {'quota': 100.0, 'used': 21.0}}

	assert generate_balance_hash(before) != generate_balance_hash(after)


def test_balance_hash_is_stable_for_equivalent_balances():
	left = {
		'account_2': {'quota': 50.0, 'used': 1.0},
		'account_1': {'quota': 100.0, 'used': 20.0},
	}
	right = {
		'account_1': {'used': 20.0, 'quota': 100.0},
		'account_2': {'used': 1.0, 'quota': 50.0},
	}

	assert generate_balance_hash(left) == generate_balance_hash(right)


@pytest.mark.parametrize('browser_token', [None, 'browser-token'])
def test_new_anyrouter_auth_and_checkin_flow(monkeypatch, browser_token, capsys, tmp_path):
	"""验证刷新令牌、浏览器令牌两种入口，以及签到前后余额查询。"""
	monkeypatch.delenv('PROVIDERS', raising=False)
	monkeypatch.chdir(tmp_path)
	provider = AppConfig.load_from_env().providers['anyrouter']
	cookies = {'new_api_refresh': 'test-cookie'}
	account = AccountConfig(cookies=cookies, api_user='123')
	requests = []

	def respond(request):
		# 全程用本地响应，不使用真实账号或调用站点。
		requests.append((request.method, request.url.path))
		assert request.headers['new-api-user'] == '123'
		if request.url.path == '/api/user/auth/refresh':
			assert 'authorization' not in request.headers
			return httpx.Response(200, json={'success': True, 'data': {'access_token': 'refreshed-token'}})
		assert request.headers['authorization'] == f'Bearer {browser_token or "refreshed-token"}'
		if request.url.path == '/api/user/self':
			return httpx.Response(200, json={'success': True, 'data': {'quota': 500000, 'used_quota': 0}})
		assert request.method == 'POST' and request.url.path == '/api/user/checkin'
		return httpx.Response(200, json={'success': True, 'data': {'quota_awarded': 12500000}})

	# 被测流程自己负责打开和关闭 Client，测试只替换网络传输。
	with patch('checkin.httpx.Client', return_value=httpx.Client(transport=httpx.MockTransport(respond))):
		success, before, after = run_check_in_requests(
			cookies, account, '测试账号', provider, access_token_override=browser_token
		)
	assert success is True and before is not None and after is not None
	assert before['quota'] == after['quota'] == 1
	assert requests == ([('POST', '/api/user/auth/refresh')] if not browser_token else []) + [
		('GET', '/api/user/self'),
		('POST', '/api/user/checkin'),
		('GET', '/api/user/self'),
	]
	assert 'browser-token' not in capsys.readouterr().out


@pytest.mark.parametrize(
	'payload, expected',
	[
		({'success': True}, True),
		({'success': False, 'message': 'You can only check in once per day'}, True),
		({'success': False, 'message_key': '已签到'}, True),
		({'success': False, 'code': 0, 'message': 'Unauthorized'}, False),
		({'ret': 1}, True),
		({'code': 0}, True),
		([], False),
		('<html><script>success = false</script></html>', False),
	],
)
def test_checkin_response_does_not_report_false_success(payload, expected):
	"""覆盖新版重复签到、旧版返回格式，以及 HTTP 200 的 WAF 验证页面。"""
	provider = ProviderConfig(name='test', domain='https://example.com')
	response = httpx.Response(200, text=payload) if isinstance(payload, str) else httpx.Response(200, json=payload)
	client = SimpleNamespace(post=lambda *args, **kwargs: response)
	assert execute_check_in(client, '测试账号', provider, {}) is expected


@pytest.mark.parametrize('cookie_name', ['session', 'new_api_refresh'])
def test_expired_refresh_cookie_stops_before_checkin(monkeypatch, capsys, tmp_path, cookie_name):
	"""刷新失败时不能继续签到，也不能把失效会话误报为成功。"""
	monkeypatch.delenv('PROVIDERS', raising=False)
	monkeypatch.chdir(tmp_path)
	provider = AppConfig.load_from_env().providers['anyrouter']
	cookies = {cookie_name: 'old-cookie'}
	account = AccountConfig(cookies=cookies, api_user='123')
	requests = []

	def respond(request):
		# 只允许一次刷新请求，后续调用会被断言发现。
		requests.append(request.url.path)
		return httpx.Response(401, json={'success': False, 'code': 'AUTH_UNAUTHORIZED'})

	# Client 的上下文由被测函数持有，避免重复进入同一个实例。
	with patch('checkin.httpx.Client', return_value=httpx.Client(transport=httpx.MockTransport(respond))):
		assert run_check_in_requests(cookies, account, '测试账号', provider) == (False, None, None)
	assert requests == ([] if cookie_name == 'session' else ['/api/user/auth/refresh'])
	assert 'new_api_refresh' in capsys.readouterr().out


@pytest.mark.parametrize('checkin_status', [200, 500])
def test_rotating_refresh_cookie_is_persisted_for_each_account(monkeypatch, tmp_path, checkin_status, capsys):
	"""多账号重复执行必须使用各自最新 Cookie；签到失败也不能丢失已轮换的值。"""
	monkeypatch.delenv('PROVIDERS', raising=False)
	monkeypatch.chdir(tmp_path)
	provider = AppConfig.load_from_env().providers['anyrouter']
	requests = []
	real_client = httpx.Client

	def respond(request):
		# 校验真实 Cookie 路径与单个请求中的同名 Cookie 数量。
		if request.url.path == '/api/user/auth/refresh':
			cookie = request.headers['cookie']
			assert cookie.count('new_api_refresh=') == 1
			value = cookie.split('new_api_refresh=', 1)[1].split(';', 1)[0]
			requests.append(value)
			return httpx.Response(
				200,
				json={'success': True, 'data': {'access_token': 'test-token'}},
				headers={'set-cookie': f'new_api_refresh={value}-next; Path=/api/user/auth; HttpOnly'},
			)
		assert 'new_api_refresh' not in request.headers.get('cookie', '')
		assert request.headers['authorization'] == 'Bearer test-token'
		if request.url.path == '/api/user/self':
			return httpx.Response(200, json={'success': True, 'data': {'quota': 500000}})
		return httpx.Response(checkin_status, json={'success': checkin_status == 200})

	# 四次调用模拟两个账号分别执行两轮，不连接真实站点。
	with patch(
		'checkin.httpx.Client', side_effect=lambda **kwargs: real_client(transport=httpx.MockTransport(respond))
	):
		for seed in ['first', 'second', 'first', 'second']:
			cookies = {'new_api_refresh': seed}
			account = AccountConfig(cookies=cookies)
			success, _, _ = run_check_in_requests(cookies, account, '测试账号', provider)
			assert success is (checkin_status == 200)
	assert requests == ['first', 'second', 'first-next', 'second-next']
	assert len(list(Path('.auth_cookies').glob('*.json'))) == 2
	assert all(
		'second-next-next' in p.read_text() or 'first-next-next' in p.read_text()
		for p in Path('.auth_cookies').glob('*.json')
	)
	assert 'test-token' not in capsys.readouterr().out


@pytest.mark.asyncio
async def test_fresh_waf_cookies_replace_old_configured_values(monkeypatch):
	"""用户复制完整 Cookie 时，旧 WAF 值不能覆盖浏览器刚取得的新值。"""
	provider = ProviderConfig(
		name='test', domain='https://example.com', bypass_method='waf_cookies', waf_cookie_names=['acw_tc']
	)

	async def fresh_cookies(*args, **kwargs):
		# 仅模拟本机浏览器取得的 WAF 值。
		return {'acw_tc': 'fresh'}

	monkeypatch.setattr('checkin.get_waf_cookies_with_browser', fresh_cookies)
	assert await prepare_cookies('测试账号', provider, {'session': 'session-cookie', 'acw_tc': 'stale'}) == {
		'session': 'session-cookie',
		'acw_tc': 'fresh',
	}


@pytest.mark.asyncio
@pytest.mark.parametrize('states', [['reward', 'already', 'failed'], ['already', 'failed'], ['failed']])
async def test_main_bark_only_contains_accounts_with_rewards(monkeypatch, states):
	"""混合多账号结果时，只有真实成功领取奖励的账号进入 Bark 内容。"""
	monkeypatch.setenv('DEBUG_MODE', 'false')
	monkeypatch.delenv('PROVIDERS', raising=False)
	accounts = [AccountConfig(cookies={}, name=state) for state in states]
	monkeypatch.setattr(checkin_module, 'load_accounts_config', lambda: accounts)
	monkeypatch.setattr(checkin_module, 'load_balance_hash', lambda: None)
	monkeypatch.setattr(checkin_module, 'save_balance_hash', MagicMock())
	sender = MagicMock()
	monkeypatch.setattr(checkin_module.notify, 'push_message', sender)

	async def account_result(account, index, app_config):
		# 模拟成功奖励、只有消耗的重复签到、认证失败，不调用真实签到接口。
		if account.name == 'failed':
			return False, None, {'success': False, 'error': 'Unauthorized'}
		before = {'success': True, 'quota': 100, 'used_quota': 20, 'display': '余额'}
		after = {**before, 'quota': 125} if account.name == 'reward' else {**before, 'quota': 80, 'used_quota': 40}
		return True, before, after

	monkeypatch.setattr(checkin_module, 'check_in_account', account_result)
	with pytest.raises(SystemExit) as stopped:
		await checkin_module.main()
	assert stopped.value.code == (0 if any(state != 'failed' for state in states) else 1)
	bark_body = sender.call_args.kwargs['bark_content']
	assert ('reward' in bark_body) is ('reward' in states)
	assert 'already' not in bark_body and 'failed' not in bark_body
	if 'reward' in states:
		assert '签到获得: +$25.00' in bark_body
