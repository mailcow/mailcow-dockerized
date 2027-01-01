from mailcow_mcp.config import Config, base_url_from_env


def test_opt_in():
    assert not Config.from_env({}).enabled
    for value in ("y", "Y ", "yy", "true", "1", ""):
        assert not Config.from_env({"SKIP_MCP": value}).enabled
    for value in ("n", "No", "n "):
        assert Config.from_env({"SKIP_MCP": value}).enabled


def test_base_url_matches_the_php_issuer():
    assert base_url_from_env({"MAILCOW_HOSTNAME": "Mail.Example.org", "HTTPS_PORT": "443"}) == "https://mail.example.org"
    assert base_url_from_env({"MAILCOW_HOSTNAME": "mail.example.org", "HTTPS_PORT": "8443"}) == "https://mail.example.org:8443"
    assert base_url_from_env({"MCP_BASE_URL": "https://proxy.example.org/"}) == "https://proxy.example.org"


def test_everything_goes_through_nginx():
    config = Config.from_env({})
    assert (config.imap_host, config.imap_port, config.smtp_host, config.smtp_port) == ("nginx", 11993, "nginx", 592)
    assert config.internal_url == "https://nginx:9083/"
