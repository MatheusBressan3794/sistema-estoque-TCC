import os
import sys
from datetime import date, timedelta
from decimal import Decimal
import django

# Configura o ambiente Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'controle_estoque.settings')
django.setup()

from django.contrib.auth.models import User
from django.utils import timezone
from alimentos.models import Alimento, Lote, Movimentacao, LogAtividade


def resolver_choice(model, field_name, desejado):
    """Encontra automaticamente o valor exato da choice no models.py (maiúsculo ou minúsculo)."""
    field = model._meta.get_field(field_name)
    if not field.choices:
        return desejado

    desejado_norm = desejado.lower().strip()
    for val, label in field.choices:
        if str(val).lower().strip() == desejado_norm or desejado_norm in str(label).lower():
            return val
    return field.choices[0][0]


def popular_banco():
    hoje = timezone.localdate()
    admin_user = User.objects.filter(is_superuser=True).first() or User.objects.first()

    print("Limpando registros antigos de estoque para evitar duplicidade...")
    Movimentacao.objects.all().delete()
    Lote.objects.all().delete()
    Alimento.objects.all().delete()

    # Lista completa dos 25 alimentos da planilha AMS-FATEC
    # Cada item define: nome, embalagem, peso_pacote, unidade, minimo_pacotes, tipo_uso, lista_de_lotes(numero, pacotes, dias_validade)
    itens_planilha = [
        # --- 1. LOTES VENCIDOS (Para demonstrar alerta vermelho e bloqueio sanitário na saída) ---
        {
            "nome": "Leite em Pó",
            "embalagem": "pacote",
            "peso": Decimal("1.00"),
            "unidade": "kg",
            "minimo": 5,
            "uso": "lanche",
            "lotes": [
                ("LOTE-105", 2, -4),   # Vencido há 4 dias (igual ao lote 105 da folha)
                ("LOTE-112", 6, 75),   # Lote novo dentro do prazo
            ],
        },
        {
            "nome": "Geleia",
            "embalagem": "pacote",
            "peso": Decimal("300.00"),
            "unidade": "g",
            "minimo": 4,
            "uso": "lanche",
            "lotes": [
                ("LOTE-06", 3, -2),    # Vencido há 2 dias (lote 6 da folha)
            ],
        },
        {
            "nome": "Biscoito Doce - Maisena",
            "embalagem": "pacote",
            "peso": Decimal("400.00"),
            "unidade": "g",
            "minimo": 6,
            "uso": "lanche",
            "lotes": [
                ("LOTE-14", 2, -6),    # Vencido há 6 dias
                ("LOTE-29", 8, 60),    # Lote dentro do prazo
            ],
        },

        # --- 2. PERTO DE VENCER (0 a 15 dias -> Alerta preventivo + Ordenação FEFO) ---
        {
            "nome": "Carne Suína",
            "embalagem": "pacote",
            "peso": Decimal("3.00"),
            "unidade": "kg",
            "minimo": 4,
            "uso": "almoco",
            "lotes": [
                ("LOTE-08", 6, 0),     # VENCE HOJE (0 dias - lote 8 da folha, 6 pcts de 3kg)
                ("LOTE-19", 5, 50),    # Lote mais novo para provar ordenação FEFO
            ],
        },
        {
            "nome": "Arroz",
            "embalagem": "pacote",
            "peso": Decimal("5.00"),
            "unidade": "kg",
            "minimo": 6,
            "uso": "almoco",
            "lotes": [
                ("LOTE-21", 3, 5),     # Vence em 5 dias (3 pcts de 5kg da folha)
                ("LOTE-35", 10, 120),  # Lote mais novo para provar ordenação FEFO
            ],
        },
        {
            "nome": "Cacau em Pó",
            "embalagem": "pacote",
            "peso": Decimal("1.00"),
            "unidade": "kg",
            "minimo": 3,
            "uso": "lanche",
            "lotes": [
                ("LOTE-05", 4, 10),    # Vence em 10 dias (lote 5 da folha)
            ],
        },
        {
            "nome": "Molho de Tomate",
            "embalagem": "pacote",
            "peso": Decimal("340.00"),
            "unidade": "g",
            "minimo": 6,
            "uso": "almoco",
            "lotes": [
                ("LOTE-11", 8, 14),    # Vence em 14 dias (limite da janela de 15 dias)
            ],
        },

        # --- 3. PRODUTOS EM FALTA OU ESTOQUE MÍNIMO ---
        {
            "nome": "Suco",
            "embalagem": "pacote",
            "peso": Decimal("1.00"),
            "unidade": "kg",
            "minimo": 5,
            "uso": "lanche",
            "lotes": [],               # 0 pacotes -> Status: Sem Estoque (marcado com X na folha)
        },
        {
            "nome": "Carne Bovina Moída",
            "embalagem": "pacote",
            "peso": Decimal("2.00"),
            "unidade": "kg",
            "minimo": 6,
            "uso": "almoco",
            "lotes": [],               # 0 pacotes -> Status: Sem Estoque
        },
        {
            "nome": "Sal",
            "embalagem": "pacote",
            "peso": Decimal("1.00"),
            "unidade": "kg",
            "minimo": 4,
            "uso": "almoco",
            "lotes": [
                ("LOTE-08", 1, 180),   # 1 pacote (mínimo 4) -> Status: Em falta
            ],
        },
        {
            "nome": "Óleo de Soja",
            "embalagem": "pacote",
            "peso": Decimal("900.00"),
            "unidade": "ml",
            "minimo": 6,
            "uso": "almoco",
            "lotes": [
                ("LOTE-18", 2, 95),    # 2 unidades de 900ml (mínimo 6) -> Status: Em falta
            ],
        },

        # --- 4. DENTRO DOS PADRÕES (Estoque saudável e validade longa) ---
        {
            "nome": "Açúcar",
            "embalagem": "pacote",
            "peso": Decimal("5.00"),
            "unidade": "kg",
            "minimo": 4,
            "uso": "lanche",
            "lotes": [
                ("LOTE-12", 8, 150),
            ],
        },
        {
            "nome": "Biscoito Doce - Chocolate",
            "embalagem": "pacote",
            "peso": Decimal("400.00"),
            "unidade": "g",
            "minimo": 5,
            "uso": "lanche",
            "lotes": [
                ("LOTE-07", 12, 85),
            ],
        },
        {
            "nome": "Biscoito Salgado - Água e Sal",
            "embalagem": "pacote",
            "peso": Decimal("400.00"),
            "unidade": "g",
            "minimo": 5,
            "uso": "lanche",
            "lotes": [
                ("LOTE-09", 10, 90),
            ],
        },
        {
            "nome": "Carne Bovina Isca",
            "embalagem": "pacote",
            "peso": Decimal("2.00"),
            "unidade": "kg",
            "minimo": 5,
            "uso": "almoco",
            "lotes": [
                ("LOTE-22", 9, 45),
            ],
        },
        {
            "nome": "Carne Frango",
            "embalagem": "pacote",
            "peso": Decimal("2.00"),
            "unidade": "kg",
            "minimo": 6,
            "uso": "almoco",
            "lotes": [
                ("LOTE-25", 11, 55),
            ],
        },
        {
            "nome": "Farinha de Mandioca",
            "embalagem": "pacote",
            "peso": Decimal("1.00"),
            "unidade": "kg",
            "minimo": 3,
            "uso": "almoco",
            "lotes": [
                ("LOTE-31", 7, 130),
            ],
        },
        {
            "nome": "Farinha de Trigo",
            "embalagem": "pacote",
            "peso": Decimal("1.00"),
            "unidade": "kg",
            "minimo": 4,
            "uso": "lanche",
            "lotes": [
                ("LOTE-33", 9, 110),
            ],
        },
        {
            "nome": "Feijão - Carioca Tipo 1",
            "embalagem": "pacote",
            "peso": Decimal("1.00"),
            "unidade": "kg",
            "minimo": 6,
            "uso": "almoco",
            "lotes": [
                ("LOTE-40", 15, 140),
            ],
        },
        {
            "nome": "Feijão - Preto in Natura",
            "embalagem": "pacote",
            "peso": Decimal("1.00"),
            "unidade": "kg",
            "minimo": 4,
            "uso": "almoco",
            "lotes": [
                ("LOTE-42", 8, 135),
            ],
        },
        {
            "nome": "Flocos de Milho",
            "embalagem": "pacote",
            "peso": Decimal("500.00"),
            "unidade": "g",
            "minimo": 4,
            "uso": "lanche",
            "lotes": [
                ("LOTE-44", 10, 100),
            ],
        },
        {
            "nome": "Fubá",
            "embalagem": "pacote",
            "peso": Decimal("1.00"),
            "unidade": "kg",
            "minimo": 3,
            "uso": "lanche",
            "lotes": [
                ("LOTE-46", 6, 115),
            ],
        },
        {
            "nome": "Macarrão",
            "embalagem": "pacote",
            "peso": Decimal("500.00"),
            "unidade": "g",
            "minimo": 6,
            "uso": "almoco",
            "lotes": [
                ("LOTE-50", 14, 160),
            ],
        },
        {
            "nome": "Macarrão - Com Vegetais",
            "embalagem": "pacote",
            "peso": Decimal("500.00"),
            "unidade": "g",
            "minimo": 4,
            "uso": "almoco",
            "lotes": [
                ("LOTE-52", 9, 155),
            ],
        },
        {
            "nome": "Torrada",
            "embalagem": "pacote",
            "peso": Decimal("160.00"),
            "unidade": "g",
            "minimo": 5,
            "uso": "lanche",
            "lotes": [
                ("LOTE-60", 12, 70),
            ],
        },
    ]

    lotes_criados = {}

    for item in itens_planilha:
        alimento = Alimento.objects.create(
            nome=item["nome"],
            embalagem=resolver_choice(Alimento, "embalagem", item["embalagem"]),
            quantidade_embalagem=item["peso"],
            unidade_medida=resolver_choice(Alimento, "unidade_medida", item["unidade"]),
            quantidade_minima=item["minimo"],
            tipo_uso=resolver_choice(Alimento, "tipo_uso", item["uso"]),
            ativo=True,
        )

        for num_lote, qtd_pacotes, dias_val in item["lotes"]:
            qtd_real = Decimal(qtd_pacotes) * item["peso"]
            lote = Lote.objects.create(
                alimento=alimento,
                numero_lote=num_lote,
                quantidade_atual=qtd_real,
                data_validade=hoje + timedelta(days=dias_val),
            )
            lotes_criados[(item["nome"], num_lote)] = (lote, item["peso"])

            # Registra a movimentação inicial de entrada
            Movimentacao.objects.create(
                lote=lote,
                tipo="ENTRADA",
                quantidade=qtd_real,
            )

    # Cria algumas saídas fictícias baseadas no consumo da planilha (ex: 50 refeições)
    # para que os relatórios e PDFs de Saídas já tenham histórico pronto
    saidas_demo = [
        ("Arroz", "LOTE-21", 3),                  # 3 pacotes de 5kg
        ("Feijão - Carioca Tipo 1", "LOTE-40", 3), # 3 pacotes de 1kg
        ("Óleo de Soja", "LOTE-18", 2),            # 2 unidades de 900ml
        ("Biscoito Doce - Chocolate", "LOTE-07", 7),
        ("Açúcar", "LOTE-12", 2),
    ]

    for nome_alimento, num_lote, pcts_saida in saidas_demo:
        if (nome_alimento, num_lote) in lotes_criados:
            lote, peso_emb = lotes_criados[(nome_alimento, num_lote)]
            Movimentacao.objects.create(
                lote=lote,
                tipo="SAIDA",
                quantidade=Decimal(pcts_saida) * peso_emb,
            )

    if admin_user:
        LogAtividade.objects.create(
            usuario=admin_user,
            acao="Carga Inicial de Demonstração",
            detalhes="Importou os 25 itens da planilha AMS-FATEC com cenários de validade e estoque mínimo."
        )

    print("Sucesso! 25 alimentos cadastrados com cenários completos para o vídeo.")


if __name__ == "__main__":
    popular_banco()