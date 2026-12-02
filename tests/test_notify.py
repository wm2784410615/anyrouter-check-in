import os
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest

# 添加项目根目录到 PATH
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from utils.notify import NotificationKit


@pytest.fixture
def notification_kit(monkeypatch):
	monkeypatch.setenv('EMAIL_USER', 'sender@example.com')
	monkeypatch.setenv('EMAIL_PASS', 'email_password')
	monkeypatch.setenv('EMAIL_TO', 'receiver@example.com')
	monkeypatch.setenv('PUSHPLUS_TOKEN', 'pushplus_token')
	monkeypatch.setenv('SERVERPUSHKEY', 'server_push_key')
	monkeypatch.setenv('DINGDING_WEBHOOK', 'https://oapi.dingtalk.com/robot/send?access_token=test_token')
	monkeypatch.setenv('FEISHU_WEBHOOK', 'https://open.feishu.cn/open-apis/bot/v2/hook/test_token')
	monkeypatch.setenv('WEIXIN_WEBHOOK', 'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test_token')
	monkeypatch.setenv('GOTIFY_URL', 'https://gotify.example.com/message')
	monkeypatch.setenv('GOTIFY_TOKEN', 'gotify_token')
	monkeypatch.setenv('TELEGRAM_BOT_TOKEN', 'telegram_token')
	monkeypatch.setenv('TELEGRAM_CHAT_ID', 'telegram_chat')
	monkeypatch.setenv('BARK_KEY', 'bark_key')
	return NotificationKit()


@pytest.fixture
def mock_httpx_client():
	with patch('httpx.Client') as mock_client_class:
		mock_response = MagicMock()
		mock_response.status_code = 200
		mock_response.json.return_value = {'code': 200}
		mock_client = MagicMock()
		mock_client.post.return_value = mock_response
		mock_client_class.return_value.__enter__.return_value = mock_client
		yield mock_client, mock_response


def test_real_notification(notification_kit):
	"""真实接口测试，需要配置.env.local文件"""
	if os.getenv('ENABLE_REAL_TEST') != 'true':
		pytest.skip('未启用真实接口测试')

	notification_kit.push_message(
		'测试消息', f'这是一条测试消息\n发送时间: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}'
	)


@patch('smtplib.SMTP_SSL')
def test_send_email(mock_smtp, notification_kit):
	mock_server = MagicMock()
	mock_smtp.return_value.__enter__.return_value = mock_server

	notification_kit.send_email('测试标题', '测试内容')

	assert mock_server.login.called
	assert mock_server.send_message.called


def test_send_pushplus(mock_httpx_client, notification_kit):
	mock_client, _ = mock_httpx_client

	notification_kit.send_pushplus('测试标题', '测试内容')

	mock_client.post.assert_called_once_with(
		'http://www.pushplus.plus/send',
		json={'token': 'pushplus_token', 'title': '测试标题', 'content': '测试内容', 'template': 'html'},
	)


def test_send_dingtalk(mock_httpx_client, notification_kit):
	mock_client, _ = mock_httpx_client

	notification_kit.send_dingtalk('测试标题', '测试内容')

	expected_webhook = 'https://oapi.dingtalk.com/robot/send?access_token=test_token'
	expected_data = {'msgtype': 'text', 'text': {'content': '测试标题\n测试内容'}}

	mock_client.post.assert_called_once_with(expected_webhook, json=expected_data)


def test_send_feishu(mock_httpx_client, notification_kit):
	mock_client, _ = mock_httpx_client

	notification_kit.send_feishu('测试标题', '测试内容')

	mock_client.post.assert_called_once()
	args = mock_client.post.call_args[1]
	assert 'card' in args['json']


def test_send_wecom(mock_httpx_client, notification_kit):
	mock_client, _ = mock_httpx_client

	notification_kit.send_wecom('测试标题', '测试内容')

	mock_client.post.assert_called_once_with(
		'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test_token',
		json={'msgtype': 'text', 'text': {'content': '测试标题\n测试内容'}},
	)


def test_send_gotify(mock_httpx_client, notification_kit):
	mock_client, _ = mock_httpx_client

	notification_kit.send_gotify('测试标题', '测试内容')

	expected_url = 'https://gotify.example.com/message?token=gotify_token'
	expected_data = {'title': '测试标题', 'message': '测试内容', 'priority': 9}

	mock_client.post.assert_called_once_with(expected_url, json=expected_data)


def test_http_response_error(notification_kit):
	response = httpx.Response(500, text='server error')

	with patch('httpx.Client') as mock_client_class:
		mock_client = MagicMock()
		mock_client.post.return_value = response
		mock_client_class.return_value.__enter__.return_value = mock_client

		with pytest.raises(RuntimeError, match='PushPlus request failed: HTTP 500'):
			notification_kit.send_pushplus('测试', '测试')


def test_http_json_error(notification_kit):
	response = httpx.Response(200, json={'errcode': 40001, 'errmsg': 'invalid token'})

	with patch('httpx.Client') as mock_client_class:
		mock_client = MagicMock()
		mock_client.post.return_value = response
		mock_client_class.return_value.__enter__.return_value = mock_client

		with pytest.raises(RuntimeError, match='PushPlus request failed: invalid token'):
			notification_kit.send_pushplus('测试', '测试')


def test_missing_config(monkeypatch):
	monkeypatch.delenv('EMAIL_USER', raising=False)
	monkeypatch.delenv('EMAIL_PASS', raising=False)
	monkeypatch.delenv('EMAIL_TO', raising=False)
	monkeypatch.delenv('PUSHPLUS_TOKEN', raising=False)
	kit = NotificationKit()

	with pytest.raises(ValueError, match='Email configuration not set'):
		kit.send_email('测试', '测试')

	with pytest.raises(ValueError, match='PushPlus Token not configured'):
		kit.send_pushplus('测试', '测试')


def test_push_message(notification_kit, monkeypatch):
	send_methods = [
		'send_email',
		'send_pushplus',
		'send_serverPush',
		'send_dingtalk',
		'send_feishu',
		'send_wecom',
		'send_gotify',
		'send_telegram',
		'send_bark',
	]
	mocks = {}
	for method_name in send_methods:
		method_mock = MagicMock()
		mocks[method_name] = method_mock
		monkeypatch.setattr(notification_kit, method_name, method_mock)

	# 通知通道测试包含明确的成功内容，符合 Bark 的默认过滤规则。
	notification_kit.push_message('测试标题', '测试内容', bark_content='测试内容')

	for method_mock in mocks.values():
		assert method_mock.called


@pytest.mark.parametrize(
	'mode, success_body, expected_body',
	[
		('true', '', None),
		('', None, None),
		('true', '账号一签到获得 $25', '账号一签到获得 $25'),
		('false', None, '账号二签到失败'),
	],
)
def test_bark_success_filter_keeps_other_channels(monkeypatch, mode, success_body, expected_body):
	"""Bark 仅发送成功内容；失败不调用 Bark，其他通知渠道仍收到原通知。"""
	monkeypatch.setenv('BARK_SUCCESS_ONLY', mode)
	kit = NotificationKit()
	mocks = {}
	for method in [
		'send_email',
		'send_pushplus',
		'send_serverPush',
		'send_dingtalk',
		'send_feishu',
		'send_wecom',
		'send_gotify',
		'send_telegram',
		'send_bark',
	]:
		# 用本地替身隔离所有发送渠道，不触发真实推送。
		mocks[method] = MagicMock()
		monkeypatch.setattr(kit, method, mocks[method])
	kit.push_message('签到结果', '账号二签到失败', bark_content=success_body)
	assert mocks['send_email'].called
	if expected_body is None:
		mocks['send_bark'].assert_not_called()
	else:
		assert mocks['send_bark'].call_args.args[1] == expected_body


def test_empty_bark_server_uses_official_api(monkeypatch, mock_httpx_client):
	"""Actions 的可选 Secret 留空时，Bark 仍能使用官方接口。"""
	monkeypatch.setenv('BARK_KEY', 'test-key')
	monkeypatch.setenv('BARK_SERVER', '')
	kit = NotificationKit()
	kit.send_bark('签到成功', '账号一获得 $25')
	client, _ = mock_httpx_client
	assert client.post.call_args.args[0] == 'https://api.day.app/push'
	assert client.post.call_args.kwargs['json']['device_key'] == 'test-key'
