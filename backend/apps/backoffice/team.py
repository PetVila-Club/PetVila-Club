"""Equipe do painel: o administrador principal (superusuário, e-mail do domínio PetVila) cadastra quem acessa o
/admin e com quais papéis. Ninguém mais gerencia acessos."""

from __future__ import annotations

import secrets

from django.contrib.auth.models import Group
from django.db import transaction
from django.db.models import Q
from rest_framework import serializers, status
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from apps.accounts.models import User
from apps.core.exceptions import DomainError
from apps.core.services import Roles, audit

ROLE_INFO = [
    {"code": Roles.GESTOR, "label": "Gestor", "description": "Tudo: preços, boxes, campanhas, resultado, custos e projeção."},
    {"code": Roles.FINANCEIRO, "label": "Financeiro", "description": "Resultado, margem, custos e projeção; vê campanhas."},
    {"code": Roles.OPERACAO, "label": "Operação", "description": "Pedidos, expedição, produtos e estoque."},
    {"code": Roles.CURADOR, "label": "Curadoria", "description": "Curadoria dos boxes e cadastro de produtos."},
    {"code": Roles.ATENDIMENTO, "label": "Atendimento", "description": "Pedidos, assinantes e campanhas (só leitura)."},
]


def require_principal(user) -> None:
    if not (user and user.is_authenticated and user.is_superuser):
        raise PermissionDenied("Só o administrador principal cadastra e altera acessos ao painel.")


def temp_password() -> str:
    return "Vila-" + secrets.token_urlsafe(9)


def payload(u: User) -> dict:
    return {"id": u.pk, "full_name": u.full_name, "email": u.email, "is_active": u.is_active,
            "is_principal": u.is_superuser, "last_login": u.last_login, "date_joined": u.date_joined,
            "roles": sorted(u.groups.filter(name__in=Roles.ALL).values_list("name", flat=True))}


class MemberSerializer(serializers.Serializer):
    full_name = serializers.CharField(max_length=160)
    email = serializers.EmailField(required=False)
    roles = serializers.ListField(child=serializers.ChoiceField(choices=Roles.ALL), allow_empty=True)
    is_active = serializers.BooleanField(required=False)


def _not_service_account(user: User) -> None:
    if user is not None and hasattr(user, "agent_api_key"):
        raise DomainError("Esta é a conta de uma chave de agente. Gerencie em Chaves de API.")


def _set_roles(user: User, roles: list[str]) -> None:
    keep = user.groups.exclude(name__in=Roles.ALL)
    user.groups.set(list(keep) + list(Group.objects.filter(name__in=roles)))


@api_view(["GET", "POST"])
def team(request):
    require_principal(request.user)
    if request.method == "GET":
        users = (User.objects.filter(Q(is_superuser=True) | Q(groups__name__in=Roles.ALL))
                 .filter(agent_api_key__isnull=True).distinct()
                 .prefetch_related("groups").order_by("-is_superuser", "-is_active", "full_name"))
        return Response({"members": [payload(u) for u in users], "roles": ROLE_INFO})

    ser = MemberSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    data = ser.validated_data
    email = (data.get("email") or "").strip().lower()
    if not email:
        raise DomainError("Informe o e-mail.")
    if not data["roles"]:
        raise DomainError("Escolha pelo menos um papel.")
    password = temp_password()
    with transaction.atomic():
        user = User.objects.filter(email__iexact=email).first()
        _not_service_account(user)
        existed = user is not None
        if existed:
            if user.is_superuser or user.groups.filter(name__in=Roles.ALL).exists():
                raise DomainError("Essa pessoa já faz parte da equipe.")
            user.full_name = user.full_name or data["full_name"]
            user.is_staff = True
            user.is_active = True
            user.save(update_fields=["full_name", "is_staff", "is_active"])
            password = None  # mantém a senha que a pessoa já usa
        else:
            user = User.objects.create_user(email=email, password=password, full_name=data["full_name"], is_staff=True)
        _set_roles(user, data["roles"])
    audit(request.user, "team_member_added", user, changes={"roles": data["roles"], "existing_account": existed})
    return Response({"member": payload(user), "temp_password": password, "existing_account": existed},
                    status=status.HTTP_201_CREATED)


@api_view(["PATCH"])
def team_member(request, pk: int):
    require_principal(request.user)
    user = User.objects.filter(pk=pk).first()
    if user is None:
        raise DomainError("Pessoa não encontrada.")
    _not_service_account(user)
    ser = MemberSerializer(data={**request.data, "full_name": request.data.get("full_name", user.full_name),
                                 "roles": request.data.get("roles", payload(user)["roles"])}, partial=False)
    ser.is_valid(raise_exception=True)
    data = ser.validated_data
    if user.pk == request.user.pk and data.get("is_active") is False:
        raise DomainError("Você não pode desativar o seu próprio acesso.")
    if user.is_superuser and user.pk != request.user.pk:
        raise DomainError("Outro administrador principal só pode ser alterado por ele mesmo.")
    if not user.is_superuser and not data["roles"] and data.get("is_active", user.is_active):
        raise DomainError("Escolha pelo menos um papel ou desative o acesso.")
    before = payload(user)
    new_email = (data.get("email") or "").strip().lower()
    if new_email and new_email != user.email:
        if User.objects.filter(email__iexact=new_email).exclude(pk=user.pk).exists():
            raise DomainError("Já existe outra conta com esse e-mail.")
        user.email = new_email
    user.full_name = data["full_name"]
    if "is_active" in data:
        user.is_active = data["is_active"]
    user.save(update_fields=["email", "full_name", "is_active"])
    _set_roles(user, data["roles"])
    after = payload(user)
    diff = {k: [before[k], after[k]] for k in ("email", "full_name", "is_active", "roles") if before[k] != after[k]}
    audit(request.user, "team_member_changed", user, changes=diff)
    return Response({"member": after})


@api_view(["POST"])
def team_reset_password(request, pk: int):
    require_principal(request.user)
    user = User.objects.filter(pk=pk).first()
    if user is None or not (user.is_superuser or user.groups.filter(name__in=Roles.ALL).exists()):
        raise DomainError("Pessoa não encontrada na equipe.")
    _not_service_account(user)
    if user.is_superuser and user.pk != request.user.pk:
        raise DomainError("Outro administrador principal só pode trocar a própria senha.")
    password = temp_password()
    user.set_password(password)
    user.save(update_fields=["password"])
    audit(request.user, "team_password_reset", user)
    return Response({"member": payload(user), "temp_password": password})
