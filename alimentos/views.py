from datetime import date, timedelta
from decimal import Decimal

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth import login as auth_login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.contrib import messages
from django.db import transaction
from django.db.models import Sum, F, Q
from django.db.models.functions import Coalesce
from django.db.models.deletion import ProtectedError
from django.utils import timezone
from django.http import Http404, HttpResponse
from django.contrib.auth.models import User
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django.utils.encoding import force_str, force_bytes
from django.contrib.auth.tokens import default_token_generator
from django.template.loader import render_to_string
from django.core.mail import EmailMessage
from django.urls import reverse
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver

from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib import colors

from .models import Alimento, Lote, Movimentacao, Perfil, LogAtividade
from .forms import CriarContaForm, CriarAlimentoForm, AlimentoForm, LoteForm, MovimentacaoForm


# --- TRILHA DE AUDITORIA: LOGIN AUTOMÁTICO ---
@receiver(user_logged_in)
def registrar_login(sender, request, user, **kwargs):
    ip = request.META.get('REMOTE_ADDR', 'Desconhecido')
    LogAtividade.objects.create(
        usuario=user,
        acao="Login no Sistema",
        detalhes=f"Acesso realizado a partir do IP: {ip}"
    )


# --- TRILHA DE AUDITORIA: VIEW RESTRITA ---
@login_required
@user_passes_test(lambda u: u.is_superuser, login_url='dashboard')
def tela_auditoria(request):
    logs = LogAtividade.objects.all().order_by('-data_hora')
    return render(request, 'alimentos/auditoria.html', {'logs': logs})


def logout_view(request):
    logout(request)
    return redirect('login')


# --- PÁGINAS GERAIS E DASHBOARD ---
def inicio(request):
    return render(request, 'alimentos/inicio.html')


@login_required(login_url='login')
def dashboard(request):
    alimentos_faltantes = Alimento.objects.filter(ativo=True).annotate(
        total_estoque=Coalesce(Sum('lotes__quantidade_atual'), Decimal('0.00')),
        estoque_minimo_calc=F('quantidade_minima') * F('quantidade_embalagem')
    ).filter(
        Q(total_estoque__lte=Decimal('0.00')) |
        Q(total_estoque__lte=F('estoque_minimo_calc'))
    )

    hoje = timezone.localdate()
    limite_vencimento = hoje + timedelta(days=15)

    lotes_proximos_vencimento = Lote.objects.filter(
        alimento__ativo=True,
        data_validade__lte=limite_vencimento,
        quantidade_atual__gt=0
    ).order_by('data_validade')

    pendentes_count = 0
    if is_coordenadora(request.user):
        pendentes_count = User.objects.filter(
            is_active=False, is_superuser=False, perfil__email_verificado=True
        ).count()

    context = {
        'alimentos_faltantes': alimentos_faltantes,
        'lotes_proximos_vencimento': lotes_proximos_vencimento,
        'hoje': hoje,
        'pendentes_count': pendentes_count,
    }
    return render(request, 'alimentos/dashboard.html', context)


# --- GESTÃO DE ALIMENTOS ---
@login_required
def listar_alimentos(request):
    busca = request.GET.get('busca', '')
    alimentos = Alimento.objects.filter(ativo=True).order_by('nome')

    if busca:
        alimentos = alimentos.filter(nome__icontains=busca)

    for alimento in alimentos:
        total_qnt = alimento.lotes.filter(quantidade_atual__gt=0).aggregate(
            total=Sum('quantidade_atual')
        )['total'] or Decimal('0.00')
        alimento.total_estoque = total_qnt

        if alimento.quantidade_embalagem and alimento.quantidade_embalagem > 0:
            alimento.pacotes_totais = float(total_qnt) / float(alimento.quantidade_embalagem)
        else:
            alimento.pacotes_totais = 0.0

    return render(
        request,
        'alimentos/lista.html',
        {
            'alimentos': alimentos,
            'busca': busca
        }
    )


@login_required
def detalhes_alimento(request, id):
    alimento = get_object_or_404(Alimento, id=id)
    lotes = alimento.lotes.filter(quantidade_atual__gt=0).order_by('data_validade')

    return render(
        request,
        'alimentos/detalhes_alimento.html',
        {
            'alimento': alimento,
            'lotes': lotes
        }
    )


@login_required
def criar_alimento(request):
    form = CriarAlimentoForm(request.POST or None)

    if form.is_valid():
        alimento = form.save()

        numero_lote = form.cleaned_data['numero_lote']
        data_validade = form.cleaned_data['data_validade']
        quantidade_pacotes = form.cleaned_data['quantidade_inicial']

        quantidade_real_estoque = quantidade_pacotes * alimento.quantidade_embalagem

        lote = Lote.objects.create(
            alimento=alimento,
            numero_lote=numero_lote,
            quantidade_atual=quantidade_real_estoque,
            data_validade=data_validade
        )

        Movimentacao.objects.create(
            lote=lote,
            tipo='ENTRADA',
            quantidade=quantidade_real_estoque
        )

        LogAtividade.objects.create(
            usuario=request.user,
            acao="Cadastro de Alimento",
            detalhes=f"Cadastrou o alimento '{alimento.nome}' com o lote inicial {numero_lote} ({quantidade_pacotes} pacotes)."
        )

        messages.success(request, 'Alimento e Lote Inicial cadastrados com sucesso!')
        return redirect('listar_alimentos')

    return render(request, 'alimentos/form.html', {'form': form})


@login_required
def atualizar_alimento(request, id):
    alimento = get_object_or_404(Alimento, id=id)
    nome_anterior = alimento.nome
    form = AlimentoForm(request.POST or None, instance=alimento)

    if form.is_valid():
        form.save()

        LogAtividade.objects.create(
            usuario=request.user,
            acao="Edição de Alimento",
            detalhes=f"Atualizou o registo do alimento '{nome_anterior}' (ID: {alimento.id})."
        )

        messages.success(request, 'Alimento atualizado com sucesso!')
        return redirect('listar_alimentos')

    return render(request, 'alimentos/form.html', {'form': form})


@login_required
def deletar_alimento(request, id):
    alimento = get_object_or_404(Alimento, id=id)
    tem_lotes = alimento.lotes.exists()
    nome_alimento = alimento.nome

    if request.method == 'POST':
        justificativa = request.POST.get('justificativa', '').strip()
        if not justificativa:
            messages.error(request, 'Informe a justificativa para remover o alimento.')
            return render(request, 'alimentos/confirmar_delete.html', {'alimento': alimento, 'tem_lotes': tem_lotes})

        if tem_lotes:
            alimento.ativo = False
            alimento.save(update_fields=['ativo'])

            LogAtividade.objects.create(
                usuario=request.user,
                acao="Exclusão Lógica de Alimento",
                detalhes=f"Desativou o alimento '{nome_alimento}' (ID: {alimento.id}). Justificativa: {justificativa}"
            )
            messages.success(request, f'O alimento "{nome_alimento}" foi inativado, mantendo seu histórico de movimentações.')
            return redirect('listar_alimentos')

        try:
            alimento.delete()
            LogAtividade.objects.create(
                usuario=request.user,
                acao="Exclusão Física de Alimento",
                detalhes=f"Excluiu definitivamente o alimento '{nome_alimento}' (sem movimentações). Justificativa: {justificativa}"
            )
            messages.success(request, 'Alimento removido definitivamente do sistema.')
        except ProtectedError:
            messages.error(request, f'Não é possível excluir "{alimento.nome}" porque existem lotes vinculados.')
            return redirect('detalhes_alimento', id=alimento.id)

        return redirect('listar_alimentos')

    return render(request, 'alimentos/confirmar_delete.html', {'alimento': alimento, 'tem_lotes': tem_lotes})


# --- LOTES E EDIÇÃO ---
@login_required
def editar_lote(request, id):
    lote = get_object_or_404(Lote, id=id)
    quantidade_antiga = lote.quantidade_atual

    form = LoteForm(request.POST or None, instance=lote)
    if form.is_valid():
        lote_atualizado = form.save()
        diferenca = lote_atualizado.quantidade_atual - quantidade_antiga

        if diferenca != 0:
            tipo_mov = 'ENTRADA' if diferenca > 0 else 'SAIDA'
            quantidade_abs = abs(diferenca)

            Movimentacao.objects.create(
                lote=lote_atualizado,
                tipo=tipo_mov,
                quantidade=quantidade_abs
            )

        LogAtividade.objects.create(
            usuario=request.user,
            acao="Edição de Lote",
            detalhes=f"Atualizou o lote '{lote_atualizado.numero_lote}' do alimento '{lote_atualizado.alimento.nome}'. Quantidade ajustada: de {quantidade_antiga} para {lote_atualizado.quantidade_atual}."
        )

        messages.success(request, 'Lote atualizado com sucesso')
        return redirect('detalhes_alimento', id=lote.alimento.id)

    return render(request, 'alimentos/lote_form.html', {'form': form, 'lote': lote})


# --- AUTENTICAÇÃO ---
def cadastro(request):
    if request.method == 'POST':
        form = CriarContaForm(request.POST)
        if form.is_valid():
            form.instance.is_active = False
            user = form.save()
            uid = urlsafe_base64_encode(force_bytes(user.pk))
            token = default_token_generator.make_token(user)
            activation_url = request.build_absolute_uri(
                reverse('ativar_conta', kwargs={'uidb64': uid, 'token': token})
            )
            mail_subject = 'Confirme o seu email - Stock Guardians'
            message = render_to_string('alimentos/email_verificacao.html', {
                'user': user,
                'uid': uid,
                'token': token,
                'activation_url': activation_url,
            })
            email = EmailMessage(mail_subject, message, to=[user.email])
            email.content_subtype = 'html'
            email.send()

            messages.success(request, 'Conta criada! Confirme o seu e-mail para entrar na fila de aprovação da coordenadora.')
            return redirect('login')
    else:
        form = CriarContaForm()
    return render(request, 'alimentos/cadastro.html', {'form': form})


def login_view(request):
    if request.method == 'POST':
        username = request.POST.get('username')
        password = request.POST.get('password')

        if username and password:
            try:
                user_obj = User.objects.get(username=username)
                if user_obj.check_password(password) and not user_obj.is_active:
                    perfil = getattr(user_obj, 'perfil', None)
                    if not perfil or not perfil.email_verificado:
                        messages.warning(request, "Aguardando confirmação de e-mail")
                    else:
                        messages.warning(request, "Aguardando aprovação da coordenadora")
                    return redirect('login')
            except User.DoesNotExist:
                pass

        form = AuthenticationForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            auth_login(request, user)
            if is_coordenadora(user):
                return redirect('listar_alimentos')
            return redirect('dashboard')
        else:
            messages.error(request, 'Usuário ou senha incorretos.')
    else:
        form = AuthenticationForm()

    return render(request, 'alimentos/login.html', {'form': form})
    

# --- MOVIMENTAÇÃO DE ESTOQUE ---
@login_required
def movimentacao_estoque(request):
    if request.method == 'POST':
        form = MovimentacaoForm(request.POST)

        if form.is_valid():
            tipo = form.cleaned_data['tipo']
            alimento = form.cleaned_data['alimento']
            lote_selecionado = form.cleaned_data['numero_lote']
            quantidade_pacotes = form.cleaned_data['quantidade']
            data_validade = form.cleaned_data.get('data_validade')
            novo_lote = form.cleaned_data.get('novo_lote')

            quantidade_real_estoque = quantidade_pacotes * alimento.quantidade_embalagem

            # --- SAÍDA ---
            if tipo == 'SAIDA':
                if not lote_selecionado:
                    messages.error(request, 'Selecione um lote válido para registrar a saída.')
                    return render(request, 'alimentos/movimentacao.html', {'form': form})

                with transaction.atomic():
                    lote = Lote.objects.select_for_update().get(pk=lote_selecionado.pk)

                    if lote.data_validade < timezone.localdate():
                        messages.error(
                            request,
                            f'O lote {lote.numero_lote} venceu em {lote.data_validade.strftime("%d/%m/%Y")} e não pode ser baixado para consumo.'
                        )
                        return render(request, 'alimentos/movimentacao.html', {'form': form})

                    if lote.quantidade_atual < quantidade_real_estoque:
                        pacotes_disponiveis = int(lote.quantidade_atual / alimento.quantidade_embalagem) if alimento.quantidade_embalagem > 0 else 0
                        messages.error(
                            request,
                            f'Quantidade insuficiente. Este lote possui apenas {pacotes_disponiveis} pacotes disponíveis.'
                        )
                        return render(request, 'alimentos/movimentacao.html', {'form': form})

                    lote.quantidade_atual -= quantidade_real_estoque
                    lote.save()

                    Movimentacao.objects.create(
                        lote=lote,
                        tipo=tipo,
                        quantidade=quantidade_real_estoque
                    )

                    LogAtividade.objects.create(
                        usuario=request.user,
                        acao="Saída de Estoque",
                        detalhes=f"Retirou {quantidade_pacotes} pacote(s) do alimento '{alimento.nome}' (Lote: {lote.numero_lote})."
                    )

                messages.success(request, 'Saída registrada com sucesso!')
                return redirect('movimentacao_estoque')

            # --- ENTRADA ---
            elif tipo == 'ENTRADA':
                if isinstance(lote_selecionado, Lote):
                    lote = lote_selecionado
                    lote.quantidade_atual += quantidade_real_estoque
                    lote.save()

                    log_detalhe = f"Adicionou {quantidade_pacotes} pacote(s) ao lote existente '{lote.numero_lote}' do alimento '{alimento.nome}'."
                else:
                    numero_lote_str = novo_lote
                    lote = Lote.objects.filter(alimento=alimento, numero_lote=numero_lote_str).first()

                    if lote:
                        lote.quantidade_atual += quantidade_real_estoque
                        lote.save()
                        log_detalhe = f"Adicionou {quantidade_pacotes} pacote(s) ao lote existente '{lote.numero_lote}' do alimento '{alimento.nome}'."
                    else:
                        if not data_validade:
                            messages.error(request, 'Informe a data de validade para criar um novo lote.')
                            return render(request, 'alimentos/movimentacao.html', {'form': form})

                        lote = Lote.objects.create(
                            alimento=alimento,
                            numero_lote=numero_lote_str,
                            quantidade_atual=quantidade_real_estoque,
                            data_validade=data_validade
                        )
                        log_detalhe = f"Criou um novo lote '{numero_lote_str}' para o alimento '{alimento.nome}' e adicionou {quantidade_pacotes} pacote(s)."

                Movimentacao.objects.create(
                    lote=lote,
                    tipo=tipo,
                    quantidade=quantidade_real_estoque
                )

                LogAtividade.objects.create(
                    usuario=request.user,
                    acao="Entrada de Estoque",
                    detalhes=log_detalhe
                )

                messages.success(request, 'Entrada registrada com sucesso!')
                return redirect('movimentacao_estoque')
    else:
        form = MovimentacaoForm()

    return render(request, 'alimentos/movimentacao.html', {'form': form})


# --- ALERTAS E ESTOQUE MÍNIMO ---
@login_required
def alerta_estoque_minimo(request):
    alimentos_criticos = Alimento.objects.filter(ativo=True).annotate(
        total_estoque=Coalesce(Sum('lotes__quantidade_atual'), Decimal('0.00')),
        estoque_minimo_calc=F('quantidade_minima') * F('quantidade_embalagem')
    ).filter(
        Q(total_estoque__lte=Decimal('0.00')) |
        Q(total_estoque__lte=F('estoque_minimo_calc'))
    )
    return render(request, 'alimentos/estoque_minimo.html', {'alimentos_criticos': alimentos_criticos})


@login_required
def produtos_em_falta(request):
    alimentos_faltantes = Alimento.objects.filter(ativo=True).annotate(
        total_estoque=Coalesce(Sum('lotes__quantidade_atual'), Decimal('0.00')),
        estoque_minimo_calc=F('quantidade_minima') * F('quantidade_embalagem')
    ).filter(
        Q(total_estoque__lte=Decimal('0.00')) |
        Q(total_estoque__lte=F('estoque_minimo_calc'))
    )
    return render(request, 'alimentos/produtos_em_falta.html', {'alimentos_faltantes': alimentos_faltantes})


# --- RELATÓRIOS E PDF ---
@login_required
def relatorios(request):
    return render(request, 'alimentos/relatorios.html')


@login_required
def relatorio_movimentacoes(request, tipo):
    tipos_validos = {
        'entradas': ('ENTRADA', 'Entradas', 'entrada'),
        'saidas': ('SAIDA', 'Saídas', 'saída'),
    }

    if tipo not in tipos_validos:
        raise Http404('Tipo de relatório inválido.')

    tipo_valor, titulo, singular = tipos_validos[tipo]
    hoje = timezone.localdate()

    try:
        data_inicio = date.fromisoformat(request.GET.get('data_inicio', ''))
    except ValueError:
        data_inicio = hoje

    try:
        data_fim = date.fromisoformat(request.GET.get('data_fim', ''))
    except ValueError:
        data_fim = hoje

    movimentacoes = Movimentacao.objects.filter(
        tipo=tipo_valor,
        data_movimentacao__range=(data_inicio, data_fim)
    ).select_related('lote', 'lote__alimento').order_by('-data_movimentacao', 'lote__alimento__nome')

    total_quantidade = movimentacoes.aggregate(total=Sum('quantidade'))['total'] or Decimal('0.00')

    return render(
        request,
        'alimentos/relatorio_movimentacoes.html',
        {
            'tipo': tipo,
            'titulo': titulo,
            'singular': singular,
            'movimentacoes': movimentacoes,
            'data_inicio': data_inicio,
            'data_fim': data_fim,
            'total_quantidade': total_quantidade,
        }
    )


@login_required
def exportar_pdf_movimentacoes(request, tipo):
    tipos_validos = {
        'entradas': ('ENTRADA', 'Relatório de Entradas'),
        'saidas': ('SAIDA', 'Relatório de Saídas'),
    }

    if tipo not in tipos_validos:
        raise Http404('Tipo de relatório inválido.')

    tipo_valor, titulo = tipos_validos[tipo]
    hoje = timezone.localdate()

    try:
        data_inicio = date.fromisoformat(request.GET.get('data_inicio', str(hoje)))
    except ValueError:
        data_inicio = hoje

    try:
        data_fim = date.fromisoformat(request.GET.get('data_fim', str(hoje)))
    except ValueError:
        data_fim = data_inicio

    movimentacoes = Movimentacao.objects.filter(
        tipo=tipo_valor,
        data_movimentacao__range=(data_inicio, data_fim)
    ).select_related('lote', 'lote__alimento').order_by('-data_movimentacao', 'lote__alimento__nome')

    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="relatorio_{tipo}_{data_inicio}_a_{data_fim}.pdf"'

    doc = SimpleDocTemplate(response, pagesize=letter, rightMargin=30, leftMargin=30, topMargin=30, bottomMargin=30)
    elementos = []

    styles = getSampleStyleSheet()
    titulo_style = ParagraphStyle(
        'TituloRelatorio',
        parent=styles['Heading1'],
        fontSize=18,
        textColor=colors.HexColor('#e65100'),
        spaceAfter=10
    )
    sub_style = ParagraphStyle(
        'SubTituloRelatorio',
        parent=styles['Normal'],
        fontSize=10,
        textColor=colors.HexColor('#666666'),
        spaceAfter=20
    )

    elementos.append(Paragraph(titulo, titulo_style))
    elementos.append(Paragraph(f"Período: {data_inicio.strftime('%d/%m/%Y')} até {data_fim.strftime('%d/%m/%Y')}", sub_style))
    elementos.append(Spacer(1, 10))

    dados_tabela = [
        ['Data', 'Alimento', 'Lote', 'Quantidade']
    ]

    for mov in movimentacoes:
        alimento = mov.lote.alimento
        if alimento.quantidade_embalagem and alimento.quantidade_embalagem > 0:
            qtd_embalagens = int(mov.quantidade / alimento.quantidade_embalagem)
            qtd_str = f"{qtd_embalagens} {alimento.get_embalagem_display()}s ({mov.quantidade:.2f} {alimento.get_unidade_medida_display()})"
        else:
            qtd_str = f"{mov.quantidade:.2f} {alimento.get_unidade_medida_display()}"

        dados_tabela.append([
            mov.data_movimentacao.strftime('%d/%m/%Y'),
            alimento.nome,
            mov.lote.numero_lote,
            qtd_str
        ])

    if len(dados_tabela) == 1:
        dados_tabela.append(['-', 'Nenhum registro encontrado para este período.', '-', '-'])

    tabela = Table(dados_tabela, colWidths=[80, 160, 110, 190])
    tabela.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f57c00')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 10),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
        ('TOPPADDING', (0, 0), (-1, 0), 8),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f9f9f9')]),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#dddddd')),
        ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
        ('FONTSIZE', (0, 1), (-1, -1), 9),
        ('BOTTOMPADDING', (0, 1), (-1, -1), 6),
        ('TOPPADDING', (0, 1), (-1, -1), 6),
    ]))

    elementos.append(tabela)

    LogAtividade.objects.create(
        usuario=request.user,
        acao="Exportação de Relatório",
        detalhes=f"Exportou um relatório PDF de {tipo_valor} para o período de {data_inicio.strftime('%d/%m/%Y')} a {data_fim.strftime('%d/%m/%Y')}."
    )

    doc.build(elementos)

    return response


# --- GESTÃO DE CONTAS E APROVAÇÕES ---
def is_coordenadora(user):
    return user.is_authenticated and (user.is_staff or user.is_superuser)


def ativar_conta(request, uidb64, token):
    try:
        uid = force_str(urlsafe_base64_decode(uidb64))
        user = User.objects.get(pk=uid)
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        user = None

    if user is not None and default_token_generator.check_token(user, token):
        perfil, _ = Perfil.objects.get_or_create(user=user)
        perfil.email_verificado = True
        perfil.save(update_fields=['email_verificado'])

        messages.success(request, "Email confirmado com sucesso! A sua conta encontra-se agora na fila para ser aprovada pela coordenadora.")
        return redirect('login')
    else:
        messages.error(request, "O link de ativação é inválido ou expirou.")
        return redirect('login')


@login_required
@user_passes_test(is_coordenadora, login_url='/')
def aprovar_contas(request):
    usuarios_pendentes = User.objects.filter(
        is_active=False, is_superuser=False, perfil__email_verificado=True
    ).select_related('perfil').order_by('-date_joined')
    usuarios_aprovados = User.objects.filter(
        is_active=True, is_superuser=False
    ).select_related('perfil').order_by('username')

    contexto = {
        'pendentes': usuarios_pendentes,
        'aprovados': usuarios_aprovados
    }
    return render(request, 'alimentos/aprovar_contas.html', contexto)


@login_required
@user_passes_test(is_coordenadora)
def aprovar_conta(request, id):
    if request.method == 'POST':
        usuario = get_object_or_404(User, id=id)
        usuario.is_active = True
        usuario.save()

        LogAtividade.objects.create(
            usuario=request.user,
            acao="Aprovação de Utilizador",
            detalhes=f"Aprovou a conta do utilizador '{usuario.username}'."
        )

        messages.success(request, f"A conta de {usuario.username} foi aprovada com sucesso!")
    return redirect('aprovar_contas')


@login_required
@user_passes_test(is_coordenadora)
def recusar_conta(request, id):
    if request.method == 'POST':
        usuario = get_object_or_404(User, id=id)
        nome = usuario.username
        usuario.delete()

        LogAtividade.objects.create(
            usuario=request.user,
            acao="Rejeição de Utilizador",
            detalhes=f"Rejeitou e excluiu a conta pendente do utilizador '{nome}'."
        )

        messages.error(request, f"A conta de {nome} foi rejeitada e removida do sistema.")
    return redirect('aprovar_contas')


@login_required
@user_passes_test(is_coordenadora)
def promover_admin(request, id):
    if request.method == 'POST':
        usuario = get_object_or_404(User, id=id)
        usuario.is_staff = True
        usuario.save()

        LogAtividade.objects.create(
            usuario=request.user,
            acao="Promoção a Administrador",
            detalhes=f"Promoveu o utilizador '{usuario.username}' a Administrador."
        )

        messages.success(request, f"O utilizador {usuario.username} foi promovido a Administrador com sucesso!")
    return redirect('aprovar_contas')


@login_required
@user_passes_test(is_coordenadora)
def rebaixar_admin(request, id):
    if request.method == 'POST':
        usuario = get_object_or_404(User, id=id)
        if usuario != request.user:
            usuario.is_staff = False
            usuario.save()

            LogAtividade.objects.create(
                usuario=request.user,
                acao="Remoção de Privilégios",
                detalhes=f"Removeu os privilégios de Administrador do utilizador '{usuario.username}'."
            )

            messages.warning(request, f"Os privilégios de administrador de {usuario.username} foram removidos.")
        else:
            messages.error(request, "Não pode remover os seus próprios privilégios de administrador.")
    return redirect('aprovar_contas')


@login_required
@user_passes_test(is_coordenadora)
def excluir_conta(request, id):
    if request.method == 'POST':
        usuario = get_object_or_404(User, id=id)
        if usuario != request.user:
            nome = usuario.username
            usuario.delete()

            LogAtividade.objects.create(
                usuario=request.user,
                acao="Exclusão de Conta",
                detalhes=f"Excluiu permanentemente a conta ativa do utilizador '{nome}'."
            )

            messages.error(request, f"A conta de {nome} foi excluída permanentemente do sistema.")
        else:
            messages.error(request, "Não pode excluir a sua própria conta ativa a partir deste painel.")
    return redirect('aprovar_contas')