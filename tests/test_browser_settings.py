import sys
from types import SimpleNamespace
from typing import Any

import pytest

from utils.browser import _parse_user_self_response, is_logged_in, launch_login_context, load_browser_login_settings


def test_browser_login_settings_records_profile_persistence(monkeypatch, tmp_path):
	monkeypatch.setenv('CHECKIN_BROWSER_PROFILE_DIR', str(tmp_path))

	settings = load_browser_login_settings('Account 1', 'agentrouter', persist_profile=False)

	assert settings.persist_profile is False
	assert settings.profile_dir == tmp_path / 'agentrouter' / 'Account 1'


@pytest.mark.asyncio
async def test_launch_login_context_uses_persistent_context_when_enabled(monkeypatch, tmp_path):
	calls = {}
	context = SimpleNamespace()

	async def fake_launch_persistent_context_async(profile_dir, **kwargs):
		calls['profile_dir'] = profile_dir
		calls['kwargs'] = kwargs
		return context

	monkeypatch.setitem(
		sys.modules,
		'cloakbrowser',
		SimpleNamespace(launch_persistent_context_async=fake_launch_persistent_context_async),
	)

	settings = load_browser_login_settings('Account 1', 'anyrouter', persist_profile=True)
	settings = settings.__class__(
		headless=settings.headless,
		humanize=False,
		wait_timeout_ms=settings.wait_timeout_ms,
		profile_dir=tmp_path / 'profiles' / 'anyrouter' / 'Account 1',
		cloakbrowser_binary_path=settings.cloakbrowser_binary_path,
		persist_profile=settings.persist_profile,
	)

	result = await launch_login_context(settings)

	assert result is context
	assert calls['profile_dir'] == str(settings.profile_dir)


@pytest.mark.asyncio
async def test_launch_login_context_closes_browser_for_ephemeral_context(monkeypatch, tmp_path):
	class FakeContext:
		def __init__(self):
			self.closed = False

		async def close(self):
			self.closed = True

	class FakeBrowser:
		def __init__(self):
			self.context = FakeContext()
			self.closed = False
			self.context_kwargs = {}
			self.launch_kwargs = {}

		async def new_context(self, **kwargs):
			self.context_kwargs = kwargs
			return self.context

		async def close(self):
			self.closed = True

	browser = FakeBrowser()

	async def fake_launch_async(**kwargs):
		browser.launch_kwargs = kwargs
		return browser

	monkeypatch.setitem(
		sys.modules,
		'cloakbrowser',
		SimpleNamespace(launch_async=fake_launch_async),
	)

	settings = load_browser_login_settings('Account 1', 'agentrouter', persist_profile=False)
	settings = settings.__class__(
		headless=settings.headless,
		humanize=False,
		wait_timeout_ms=settings.wait_timeout_ms,
		profile_dir=tmp_path / 'profiles' / 'agentrouter' / 'Account 1',
		cloakbrowser_binary_path=settings.cloakbrowser_binary_path,
		persist_profile=settings.persist_profile,
	)

	context = await launch_login_context(settings)
	await context.close()

	assert context.closed is True
	assert browser.closed is True
	assert not settings.profile_dir.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize('path', ['/dashboard', '/wallet', '/profile', '/console', '/sign-in?redirect=/console'])
async def test_new_and_legacy_login_redirects(path):
	"""新版控制台可识别，登录页的 redirect 参数不会被误判。"""
	# 此测试只需要 url，用最小页面替身隔离浏览器运行时。
	page: Any = SimpleNamespace(url=f'https://example.com{path}')
	assert await is_logged_in(page) is (not path.startswith('/sign-in'))


@pytest.mark.asyncio
@pytest.mark.parametrize('source', ['refresh', 'self'])
async def test_browser_verification_captures_new_access_token(source):
	"""从实际新版刷新响应或已认证请求中保留令牌，HTTP 阶段无需再次刷新。"""
	profile = {'id': 123, 'username': 'test'}
	payload = {
		'success': True,
		'data': {'user': profile, 'access_token': 'test-token'} if source == 'refresh' else profile,
	}

	async def response_json():
		# 只模拟响应结构，不包含真实账号数据。
		return payload

	response = SimpleNamespace(
		url='https://example.com/api/user/auth/refresh' if source == 'refresh' else 'https://example.com/api/user/self',
		status=200,
		json=response_json,
		request=SimpleNamespace(headers={'authorization': 'Bearer test-token'}),
	)
	assert await _parse_user_self_response(response) == {**profile, 'access_token': 'test-token'}
