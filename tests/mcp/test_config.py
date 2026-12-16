from mailcow_mcp.config import Config, base_url_from_env


def test_opt_in():
    assert not Config.from_env({}).enabled
    assert not Config.from_env({"SKIP_MCP": "y"}).enabled
    assert Config.from_env({"SKIP_MCP": "n"}).enabled


def test_base_url_matches_the_php_issuer():
    assert base_url_from_env({"MAILCOW_HOSTNAME": "Mail.Example.org", "HTTPS_PORT": "443"}) == "https://mail.example.org"
    assert base_url_from_env({"MAILCOW_HOSTNAME": "mail.example.org", "HTTPS_PORT": "8443"}) == "https://mail.example.org:8443"
    assert base_url_from_env({"MCP_BASE_URL": "https://proxy.example.org/"}) == "https://proxy.example.org"


def test_api_url_follows_the_https_port():
    assert Config.from_env({"HTTPS_PORT": "8443"}).api_url == "https://nginx:8443/api/v1"
