"""WhatsApp: webhook assinado, resposta do bot, passagem para a equipe, descadastro, boas-vindas e /admin."""

import hashlib
import hmac
import json
from datetime import timedelta

import pytest
from django.core import mail
from django.utils import timezone

from apps.core.models import OperationalSetting
from apps.marketing.models import Contact
from apps.whatsapp import bot, client, services
from apps.whatsapp.models import Conversation, Message

HOOK = "/api/v1/whatsapp/webhook/"
WA = "5511988887777"


@pytest.fixture(autouse=True)
def wa(settings, monkeypatch):
    settings.WHATSAPP_BOT_ENABLED = True
    settings.WHATSAPP_ACCESS_TOKEN = "token-secreto"
    settings.WHATSAPP_PHONE_NUMBER_ID = "123"
    settings.WHATSAPP_API_VERSION = "v25.0"
    settings.WHATSAPP_APP_SECRET = "segredo"
    settings.WHATSAPP_VERIFY_TOKEN = "verifica"
    settings.WHATSAPP_WELCOME_TEMPLATE_NAME = "boas_vindas"
    settings.ANTHROPIC_API_KEY = "test-key"
    state = {"sent": [], "spawned": [], "answer": bot.Answer("Oi! Como posso ajudar?"), "asked": 0}

    def post(payload):
        state["sent"].append(payload)
        return f"wamid.out{len(state['sent'])}"

    def ask(conv):
        state["asked"] += 1
        if callable(state["answer"]):
            return state["answer"](conv)
        return state["answer"]

    monkeypatch.setattr(client, "_post", post)
    monkeypatch.setattr(bot, "ask", ask)
    monkeypatch.setattr(services, "spawn", lambda *a: state["spawned"].append(a))
    return state


@pytest.fixture
def bot_on(db):
    OperationalSetting.objects.update_or_create(key="whatsapp_bot_active", defaults={"value": True})


def event(text="Oi", wamid="wamid.1", sender=WA, number="123", **msg):
    message = {"from": sender, "id": wamid, "type": "text", "text": {"body": text}, **msg}
    return {"entry": [{"changes": [{"field": "messages", "value": {
        "metadata": {"phone_number_id": number}, "contacts": [{"wa_id": sender, "profile": {"name": "Ana"}}],
        "messages": [message]}}]}]}


def status(wamid, value, **extra):
    return {"entry": [{"changes": [{"field": "messages", "value": {
        "metadata": {"phone_number_id": "123"}, "statuses": [{"id": wamid, "status": value, **extra}]}}]}]}


def post(api, payload, secret="segredo"):
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return api.post(HOOK, data=body, content_type="application/json", HTTP_X_HUB_SIGNATURE_256=sig)


def talk(api, capture, **kw):
    with capture(execute=True):
        assert post(api, event(**kw)).status_code == 200
    conv = Conversation.objects.get(phone="11988887777")
    services.reply(conv.pk, pause=0)
    conv.refresh_from_db()
    return conv


def contact(**kw):
    return Contact.objects.create(**{"email": "ana@example.com", "name": "Ana Souza", "phone": "11988887777",
                                     "whatsapp_opt_in": True, **kw})


def test_verificacao_e_assinatura(api, db, settings):
    q = {"hub.mode": "subscribe", "hub.verify_token": "verifica", "hub.challenge": "42"}
    assert api.get(HOOK, q).content == b"42"
    assert api.get(HOOK, {**q, "hub.verify_token": "errado"}).status_code == 403
    assert post(api, event(), secret="outro").status_code == 401
    settings.WHATSAPP_APP_SECRET = ""
    assert post(api, event(), secret="").status_code == 401
    assert not Message.objects.exists()


def test_bot_responde_uma_vez_e_ignora_reenvio(api, bot_on, wa, django_capture_on_commit_callbacks):
    person = contact()
    conv = talk(api, django_capture_on_commit_callbacks)
    assert conv.contact == person and conv.name == "Ana Souza"
    assert wa["spawned"] == [("--reply", str(conv.pk))]
    assert wa["sent"][0]["to"] == WA and wa["sent"][0]["text"]["body"] == "Oi! Como posso ajudar?"
    assert not conv.bot_pending and conv.bot_busy_until is None
    talk(api, django_capture_on_commit_callbacks)  # mesmo wamid
    assert len(wa["sent"]) == 1


def test_outro_numero_da_conta_e_ignorado(api, bot_on):
    assert post(api, event(number="999")).status_code == 200
    assert not Conversation.objects.exists()


def test_numero_sem_nono_digito_acha_o_contato(api, bot_on, wa, django_capture_on_commit_callbacks):
    person = contact()
    conv = talk(api, django_capture_on_commit_callbacks, sender="551188887777")
    assert conv.contact == person
    assert wa["sent"][0]["to"] == "551188887777"  # responde ao número como a Meta conhece


def test_mensagem_nova_durante_a_resposta_gera_uma_resposta_so(api, bot_on, wa, django_capture_on_commit_callbacks):
    def answer(conv):
        if wa["asked"] == 1:
            services.handle_webhook(event(text="E o preço?", wamid="wamid.2"))
            return bot.Answer("resposta velha")
        return bot.Answer("resposta completa")

    wa["answer"] = answer
    talk(api, django_capture_on_commit_callbacks)
    assert [p["text"]["body"] for p in wa["sent"]] == ["resposta completa"]


def test_equipe_assume_enquanto_o_bot_pensa(api, bot_on, wa, django_capture_on_commit_callbacks):
    def answer(conv):
        services.take(conv)
        return bot.Answer("não deve sair")

    wa["answer"] = answer
    talk(api, django_capture_on_commit_callbacks)
    assert wa["sent"] == []


def test_passagem_para_a_equipe(api, bot_on, wa, django_capture_on_commit_callbacks):
    wa["answer"] = bot.Answer("Vou chamar a equipe.", handoff=True, reason="Pedido atrasado")
    conv = talk(api, django_capture_on_commit_callbacks, text="Meu pedido não chegou, segredo123")
    assert conv.mode == "human" and conv.waiting_reason == "Pedido atrasado"
    assert len(mail.outbox) == 1 and "segredo123" not in mail.outbox[0].body and "98888" not in mail.outbox[0].body
    talk(api, django_capture_on_commit_callbacks, wamid="wamid.2")
    assert len(wa["sent"]) == 1  # com a equipe, o bot fica quieto


def test_falha_da_ia_chama_a_equipe(api, bot_on, wa, django_capture_on_commit_callbacks):
    def answer(conv):
        raise RuntimeError("fora do ar")

    wa["answer"] = answer
    conv = talk(api, django_capture_on_commit_callbacks)
    assert conv.mode == "human" and wa["sent"][0]["text"]["body"] == services.FALLBACK_REPLY


def test_audio_pede_texto_sem_chamar_a_ia(api, bot_on, wa, django_capture_on_commit_callbacks):
    talk(api, django_capture_on_commit_callbacks, type="audio", audio={"id": "1"})
    assert wa["asked"] == 0 and wa["sent"][0]["text"]["body"] == services.MEDIA_REPLY


@pytest.mark.parametrize("text", ["SAIR", "Parar.", "não quero receber"])
def test_descadastro_por_palavra(api, bot_on, wa, django_capture_on_commit_callbacks, text):
    person = contact()
    talk(api, django_capture_on_commit_callbacks, text=text)
    person.refresh_from_db()
    assert not person.whatsapp_opt_in and wa["asked"] == 0
    assert wa["sent"][0]["text"]["body"] == services.OPT_OUT_REPLY


def test_descadastro_vale_com_o_bot_desligado(api, db, wa):
    person = contact()
    post(api, event(text="sair"))
    person.refresh_from_db()
    assert not person.whatsapp_opt_in and wa["sent"] == []


def test_bot_desligado_so_guarda_e_avisa_no_painel(api, db, wa, django_capture_on_commit_callbacks):
    conv = talk(api, django_capture_on_commit_callbacks)
    assert wa["spawned"] == [] and wa["sent"] == []
    assert conv.waiting_team_since and conv.messages.count() == 1


def test_status_so_avanca_e_falha_libera_as_boas_vindas(api, db, wa):
    msg = services.send_welcome(contact())
    for value, expected in (("read", "read"), ("sent", "read")):
        post(api, status(msg.wamid, value))
        msg.refresh_from_db()
        assert msg.status == expected
    post(api, status(msg.wamid, "failed", errors=[{"code": 131026, "title": "Undeliverable"}]))
    msg.refresh_from_db()
    assert msg.status == "failed" and "131026" in msg.error and msg.dedupe_key is None


def test_boas_vindas_exigem_aceite_e_saem_uma_vez(db, wa, settings):
    from apps.core.exceptions import DomainError

    with pytest.raises(DomainError):
        services.send_welcome(contact(email="b@example.com", whatsapp_opt_in=False))
    person = contact()
    services.send_welcome(person)
    template = wa["sent"][0]["template"]
    assert template["name"] == "boas_vindas" and template["components"][0]["parameters"][0]["text"] == "Ana"
    with pytest.raises(DomainError):
        services.send_welcome(person)
    settings.WHATSAPP_BOT_ENABLED = False
    with pytest.raises(DomainError):
        services.send_welcome(contact(email="c@example.com", phone="11977776666"))
    assert len(wa["sent"]) == 1


def test_cadastro_novo_so_manda_boas_vindas_se_ligado_e_com_aceite(api, db, wa, django_capture_on_commit_callbacks):
    def signup(email, opt_in):
        with django_capture_on_commit_callbacks(execute=True):
            r = api.post("/api/v1/crm/signup/", {"name": "Ana", "email": email, "phone": "11988887777",
                         "accept_privacy": True, "whatsapp_opt_in": opt_in}, format="json")
        assert r.status_code == 201

    signup("a@example.com", True)
    assert wa["spawned"] == []
    OperationalSetting.objects.update_or_create(key="whatsapp_welcome_active", defaults={"value": True})
    signup("b@example.com", False)
    assert wa["spawned"] == []
    signup("c@example.com", True)
    assert wa["spawned"] == [("--welcome", str(Contact.objects.get(email="c@example.com").pk))]


def test_conversa_presa_vai_para_a_equipe(db):
    old = timezone.now() - timedelta(hours=1)
    conv = Conversation.objects.create(phone="11988887777", wa_id=WA, bot_pending=True, last_inbound_at=old)
    assert services.retry_stuck() == 1
    conv.refresh_from_db()
    assert conv.mode == "human" and not conv.bot_pending


def test_admin_responde_dentro_de_24h(auth, staff, api, wa):
    post(api, event())
    conv = Conversation.objects.get()
    team = auth(staff["atendimento"])
    url = f"/api/v1/admin/whatsapp/conversations/{conv.pk}/"
    assert team.get("/api/v1/admin/whatsapp/conversations/?show=waiting").json()["results"][0]["last_text"] == "Oi"
    data = team.post(url + "reply/", {"text": "Oi, Ana!"}, format="json").json()
    assert data["mode"] == "human" and data["waiting_since"] is None and data["messages"][-1]["author"] == "team"
    assert team.post(url + "release/").json()["mode"] == "bot"
    Conversation.objects.update(last_inbound_at=timezone.now() - timedelta(hours=25))
    assert team.post(url + "reply/", {"text": "Oi"}, format="json").status_code == 400
    assert len(wa["sent"]) == 1


def test_admin_permissoes_e_configuracao(auth, staff):
    url = "/api/v1/admin/whatsapp/"
    assert auth(staff["curador"]).get(url).status_code == 403
    assert auth(staff["atendimento"]).patch(url, {"bot_active": True}, format="json").status_code == 403
    data = auth(staff["gestor"]).patch(url, {"bot_active": True, "notes": "Loja física: não temos."}, format="json").json()
    assert data["bot_active"] is True and "token-secreto" not in json.dumps(data)
    assert "Loja física: não temos." in bot.knowledge()


def test_conhecimento_usa_precos_publicos(seeded):
    text = bot.knowledge()
    assert "Vila Care" in text and "R$ " in text and "custo" not in text.replace("sem custo", "")


def test_exclusao_do_cliente_apaga_a_conversa(tutor, api):
    from apps.backoffice.customer_purge import _delete_leads

    tutor.phone = "(11) 98888-7777"
    post(api, event())
    _delete_leads(tutor)
    assert not Conversation.objects.exists()


def test_ia_recebe_historico_e_esquema(db, monkeypatch, settings):
    """O pedido real à API: começa pelo cliente, usa saída estruturada e recusa resposta cortada."""
    import importlib
    from types import SimpleNamespace

    import anthropic

    real = importlib.reload(bot)  # desfaz o ask fixo da fixture
    calls = []
    out = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(
        {"reply": "Olá!", "handoff": False, "handoff_reason": "", "opt_out": False}))])

    class Fake:
        def __init__(self, **kw):
            self.beta = SimpleNamespace(messages=SimpleNamespace(create=lambda **k: calls.append(k) or out))

    monkeypatch.setattr(anthropic, "Anthropic", Fake)
    conv = Conversation.objects.create(phone="11988887777", wa_id=WA)
    for author, text in (("bot", "Boas-vindas"), ("customer", "Oi")):
        Message.objects.create(conversation=conv, author=author, text=text, status="sent")
    assert real.ask(conv).reply == "Olá!"
    assert [m["role"] for m in calls[0]["messages"]] == ["user", "assistant", "user"]
    assert calls[0]["output_config"]["format"]["schema"]["additionalProperties"] is False
    out.stop_reason = "max_tokens"
    with pytest.raises(RuntimeError):
        real.ask(conv)


def test_setup_ativa_o_numero_e_liga_os_avisos(settings, monkeypatch):
    from types import SimpleNamespace

    from django.core.management import CommandError, call_command

    from apps.whatsapp.management.commands import whatsapp_setup

    calls = []

    def fake_post(url, json, headers, timeout):
        calls.append((url.removeprefix("https://graph.facebook.com/v25.0/"), json))
        return SimpleNamespace(ok=True, json=lambda: {"success": True})

    monkeypatch.setattr(client.requests, "post", fake_post)
    monkeypatch.setattr(whatsapp_setup, "getpass", lambda _: "123456")
    settings.WHATSAPP_BUSINESS_ACCOUNT_ID = ""
    with pytest.raises(CommandError):
        call_command("whatsapp_setup")
    settings.WHATSAPP_BUSINESS_ACCOUNT_ID = "777"
    call_command("whatsapp_setup")
    assert calls == [("123/register", {"messaging_product": "whatsapp", "pin": "123456"}), ("777/subscribed_apps", {})]
