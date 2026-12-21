from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth import login, logout, authenticate
from django.contrib.auth.decorators import login_required
from django.utils import timezone
from django.contrib import messages
from .models import (
    Caso, CaseStatus, Actividad, Documento, ActualizacionCliente,
    MensajeCliente, ConfiguracionMensajes, ConfiguracionDashboard, Credencial,
    Checklist, CaseChecklist, CaseChecklistItem, TipoCaso, SubTipoCaso, CategoriaDocumento,
    Derivado, Agencia, UserProfile, PlantillaInstruccion, InstruccionCaso
)
from django.contrib.auth.models import User
from django.contrib.auth.forms import AuthenticationForm
from django.db import transaction
from .forms import DocumentoClienteForm, MensajeClienteForm, ActualizacionForm, NuevoCasoForm, CasoEditarForm
from formularios.models import Formulario, RespuestaFormulario
from django.core.paginator import Paginator
from .constants import PLAN_DETAILS

# ─────────────────────────────────────────────────────────────────────────────
#  PREPARADOR: DASHBOARD
# ─────────────────────────────────────────────────────────────────────────────
def pricing(request):
    # Security: Clients don't manage agency subscriptions
    if request.user.is_authenticated and request.user.profile.tipo == 'CLIENTE':
        return redirect('client_portal')

    # Convertir a lista para facilitar el rendering
    planes = []
    for plan_key, detail in PLAN_DETAILS.items():
        if plan_key != 'ENTERPRISE': # Enterprise se maneja aparte al final
            detail['key'] = plan_key
            planes.append(detail)
    
    enterprise = PLAN_DETAILS['ENTERPRISE']
    enterprise['key'] = 'ENTERPRISE'

    context = {
        'planes': planes,
        'enterprise': enterprise,
    }
    return render(request, 'crm/pricing.html', context)


# @login_required (Removed to allow landing page reach unauthenticated users)
def dashboard(request):
    if not request.user.is_authenticated:
        if request.method == 'POST':
            form = AuthenticationForm(request, data=request.POST)
            if form.is_valid():
                user = form.get_user()
                is_demo = False
                if hasattr(user, 'profile'):
                    is_demo = user.profile.is_demo
                
                if is_demo:
                    from django.core.management import call_command
                    call_command('setup_demo')
                    messages.info(request, "🛡️ Modo Demo Activado: Los datos se han reseteado para tu exploración. Nada de lo que crees aquí es persistente.")
                    user.refresh_from_db()
                login(request, user)
                return redirect('dashboard')
        else:
            form = AuthenticationForm()
        return render(request, 'crm/landing.html', {'form': form})
    # Multi-tenant: obtain agency
    if not hasattr(request.user, 'profile'):
        if request.user.is_superuser:
            # Auto-create profile for superuser if an agency exists
            first_agencia = Agencia.objects.first()
            if first_agencia:
                UserProfile.objects.create(user=request.user, agencia=first_agencia, tipo='MIEMBRO', es_admin_agencia=True)
                messages.info(request, f"Se ha creado automáticamente un perfil para el superusuario vinculado a la agencia: {first_agencia.nombre}")
            else:
                messages.error(request, "Eres superusuario pero no hay ninguna Agencia creada en la base de datos. Crea una en /admin/ primero.")
                return redirect('logout')
        else:
            messages.error(request, "Tu usuario no tiene una agencia asignada. Contacta al soporte.")
            return redirect('logout')
        
    # Security Check: Clients should go to their dedicated portal, not the staff dashboard
    if request.user.profile.tipo == 'CLIENTE':
        return redirect('client_portal')

    agencia = request.user.profile.agencia

    hoy = timezone.now().date()
    # Base de actividades del preparador (filtrado por agencia)
    actividades_base = Actividad.objects.filter(
        caso__agencia=agencia
    ).exclude(status='COMPLETADA').select_related('caso')

    vencidas = actividades_base.filter(fecha_vencimiento__lt=hoy).order_by('fecha_vencimiento')
    tareas_hoy = actividades_base.filter(fecha_programada=hoy).order_by('prioridad_alta', 'fecha_vencimiento')

    # Mensajes no respondidos: casos donde el último mensaje es del cliente
    casos_con_mensajes = Caso.objects.filter(preparador=request.user).prefetch_related('mensajes')
    threads_sin_respuesta = []
    for caso in casos_con_mensajes:
        ultimo = caso.mensajes.last()
        if ultimo and ultimo.remitente == caso.beneficiario_principal:
            threads_sin_respuesta.append({
                'caso': caso,
                'ultimo_mensaje': ultimo,
                'total': caso.mensajes.count(),
            })

    # Handle reply from dashboard
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'dashboard_reply':
            caso_pk = request.POST.get('caso_pk')
            contenido = request.POST.get('contenido', '').strip()
            caso_obj = get_object_or_404(Caso, pk=caso_pk, preparador=request.user)
            if contenido:
                MensajeCliente.objects.create(
                    caso=caso_obj,
                    remitente=request.user,
                    contenido=contenido,
                    leido=True,
                )
                messages.success(request, f'💬 Respuesta enviada en "{caso_obj.titulo}".')
            return redirect('dashboard')
            
        elif action == 'approve_deletion_dash':
            cliente_id = request.POST.get('cliente_id')
            if cliente_id:
                cliente_profile = get_object_or_404(UserProfile, id=cliente_id, agencia=agencia)
                nombre_cliente = cliente_profile.user.get_full_name() or cliente_profile.user.username
                cliente_profile.user.delete()
                messages.success(request, f'✅ Perfil del cliente "{nombre_cliente}" ha sido eliminado.')
            return redirect('dashboard')
            
        elif action == 'decline_deletion_dash':
            cliente_id = request.POST.get('cliente_id')
            if cliente_id:
                cliente_profile = get_object_or_404(UserProfile, id=cliente_id, agencia=agencia)
                cliente_profile.solicita_eliminacion = False
                cliente_profile.save()
                nombre_cliente = cliente_profile.user.get_full_name() or cliente_profile.user.username
                messages.info(request, f'🚫 Solicitud de eliminación para "{nombre_cliente}" fue rechazada.')
            return redirect('dashboard')

        elif action == 'edit_case_dash':
            caso_pk = request.POST.get('caso_pk')
            caso_obj = get_object_or_404(Caso, pk=caso_pk, agencia=agencia, esta_archivado=False)
            form = CasoEditarForm(request.POST, agencia=agencia)
            if form.is_valid():
                caso_obj.titulo = form.cleaned_data['titulo']
                caso_obj.status_actual = form.cleaned_data['status_actual']
                caso_obj.tipo = form.cleaned_data['tipo']
                caso_obj.sub_tipo = form.cleaned_data['sub_tipo']
                caso_obj.preparador = form.cleaned_data['preparador']
                caso_obj.save()
                messages.success(request, f'✅ Detalles del caso "{caso_obj.titulo}" actualizados.')
            else:
                messages.error(request, 'No se pudo actualizar el caso. Verifica los campos.')
            return redirect('dashboard')

    # Actividades próximas a vencer (por agencia)
    config_dash = ConfiguracionDashboard.get_config(agencia)
    fecha_limite = hoy + timezone.timedelta(days=config_dash.dias_proximos_vencer)
    proximas_vencer = actividades_base.filter(
        fecha_vencimiento__gt=hoy,
        fecha_vencimiento__lte=fecha_limite
    ).exclude(fecha_programada=hoy).order_by('fecha_vencimiento')

    # Documentos recientes de su agencia
    documentos_recientes = Documento.objects.filter(
        caso__agencia=agencia
    ).order_by('-fecha_subida')[:10]

    # Todos los casos de la agencia (No archivados por defecto)
    mostrar_archivados = request.GET.get('ver') == 'archivados'
    casos_preparador_qs = Caso.objects.filter(agencia=agencia, esta_archivado=mostrar_archivados).order_by('-fecha_apertura')
    
    # Filtro de búsqueda
    from django.db.models import Q
    query = request.GET.get('q')
    if query:
        casos_preparador_qs = casos_preparador_qs.filter(
            Q(titulo__icontains=query) |
            Q(sub_tipo__nombre__icontains=query) |
            Q(tipo__nombre__icontains=query) |
            Q(beneficiario_principal__first_name__icontains=query) |
            Q(beneficiario_principal__last_name__icontains=query) |
            Q(beneficiario_principal__username__icontains=query) |
            Q(preparador__first_name__icontains=query) |
            Q(preparador__last_name__icontains=query) |
            Q(preparador__username__icontains=query) |
            Q(derivados__nombre__icontains=query) |
            Q(derivados__apellido__icontains=query)
        ).distinct()
    
    # Paginación (Obligatoria según requerimiento)
    paginator = Paginator(casos_preparador_qs, 10)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    # Info de Plan y Límites
    limites = agencia.limites_actuales
    casos_activos = agencia.casos_activos_count
    porcentaje_uso = agencia.uso_casos_porcentaje
    
    plan_warning = None
    if porcentaje_uso >= 100:
        plan_warning = "danger"
    elif porcentaje_uso >= 80:
        plan_warning = "warning"

    # Información de Demo
    is_demo = request.user.profile.is_demo

    # Form for creating new cases
    nuevo_caso_form = NuevoCasoForm(agencia=agencia)

    # Form compartido para editar casos desde el dashboard
    caso_editar_form = CasoEditarForm(agencia=agencia)
    preparadores = caso_editar_form.fields['preparador'].queryset

    # Clientes solicitando eliminación
    clientes_eliminacion = UserProfile.objects.filter(agencia=agencia, solicita_eliminacion=True).select_related('user')

    context = {
        'vencidas': vencidas,
        'tareas_hoy': tareas_hoy,
        'proximas_vencer': proximas_vencer,
        'config_dash': config_dash,
        'threads_sin_respuesta': threads_sin_respuesta,
        'documentos_recientes': documentos_recientes,
        'page_obj': page_obj,
        'agencia': agencia,
        'clientes_eliminacion': clientes_eliminacion,
        'limites': limites,
        'casos_activos': casos_activos,
        'porcentaje_uso': porcentaje_uso,
        'plan_warning': plan_warning,
        'ver_archivados': mostrar_archivados,
        'is_demo': is_demo,
        'nuevo_caso_form': nuevo_caso_form,
        'caso_editar_form': caso_editar_form,
        'preparadores': preparadores,
    }
    return render(request, 'crm/dashboard.html', context)


@login_required
def crear_caso(request):
    """Create a new case from the dashboard modal."""
    profile = request.user.profile
    if profile.tipo != 'MIEMBRO':
        return redirect('client_portal')

    agencia = profile.agencia

    if request.method != 'POST':
        return redirect('dashboard')

    form = NuevoCasoForm(request.POST, agencia=agencia)
    if not form.is_valid():
        for field, errors in form.errors.items():
            for error in errors:
                messages.error(request, f'{form.fields[field].label if field in form.fields else field}: {error}')
        return redirect('dashboard')

    # Check plan limit
    limites = agencia.limites_actuales
    if agencia.casos_activos_count >= limites['casos']:
        messages.error(request, f'⚠️ Límite de casos alcanzado ({limites["casos"]}) para el plan {agencia.plan}. Archiva casos o cambia de plan.')
        return redirect('dashboard')

    from django.contrib.auth.models import User
    from .models import UserProfile, Credencial

    # Create or get client user
    username_cliente = form.cleaned_data['username_cliente']
    password_cliente = form.cleaned_data['password_cliente']
    nombre_cliente = form.cleaned_data['nombre_cliente']
    email_cliente = form.cleaned_data.get('email_cliente', '')

    if User.objects.filter(username=username_cliente).exists():
        cliente_user = User.objects.get(username=username_cliente)
        # Update password if provided
        cliente_user.set_password(password_cliente)
        cliente_user.save()
    else:
        # Split name into first/last
        name_parts = nombre_cliente.split(' ', 1)
        first_name = name_parts[0]
        last_name = name_parts[1] if len(name_parts) > 1 else ''

        cliente_user = User.objects.create_user(
            username=username_cliente,
            password=password_cliente,
            first_name=first_name,
            last_name=last_name,
            email=email_cliente,
            is_staff=False,
        )
        # Create UserProfile as CLIENTE for this agency
        UserProfile.objects.create(
            user=cliente_user,
            agencia=agencia,
            tipo='CLIENTE',
        )

    # Create the case
    caso = Caso(
        agencia=agencia,
        titulo=form.cleaned_data['titulo'],
        tipo=form.cleaned_data['tipo'],
        sub_tipo=form.cleaned_data['sub_tipo'],
        beneficiario_principal=cliente_user,
        preparador=form.cleaned_data['preparador'],
        status_actual=form.cleaned_data['status_inicial'],
    )
    caso.save()

    # Auto-save client portal credentials to the vault
    Credencial.objects.create(
        caso=caso,
        sitio_web='Portal MyVisaCRM',
        usuario=username_cliente,
        password=password_cliente,
    )

    messages.success(request, f'✅ Caso "{caso.titulo}" creado exitosamente y asignado a {caso.preparador.get_full_name() or caso.preparador.username}.')
    # Use ?success=true to avoid the demo reset in dashboard view
    return redirect('/?success=true')


# ─────────────────────────────────────────────────────────────────────────────
#  PREPARADOR: FUNNEL / KANBAN
# ─────────────────────────────────────────────────────────────────────────────
@login_required
def funnel_view(request):
    if request.user.profile.tipo != 'MIEMBRO':
        return redirect('client_portal')

    tipo_filtro = request.GET.get('tipo', '')
    sub_tipo_filtro = request.GET.get('sub_tipo', '')
    view_type = request.GET.get('view', 'kanban') # Default to kanban

    agencia = request.user.profile.agencia
    estados = CaseStatus.objects.filter(agencia=agencia).order_by('orden')
    casos_preparador = Caso.objects.filter(agencia=agencia).select_related('status_actual', 'tipo', 'sub_tipo')

    if tipo_filtro:
        casos_preparador = casos_preparador.filter(tipo_id=tipo_filtro)
    if sub_tipo_filtro:
        casos_preparador = casos_preparador.filter(sub_tipo_id=sub_tipo_filtro)

    # Grouping by status for Kanban
    casos_por_estado = {estado: [] for estado in estados}
    for caso in casos_preparador:
        if caso.status_actual in casos_por_estado:
            casos_por_estado[caso.status_actual].append(caso)

    # Grouping by Type for Horizontal Swimlanes
    tipos = TipoCaso.objects.filter(agencia=agencia)
    casos_por_tipo = {tipo: [] for tipo in tipos}
    for caso in casos_preparador:
        if caso.tipo in casos_por_tipo:
            casos_por_tipo[caso.tipo].append(caso)

    context = {
        'estados': estados,
        'casos_por_estado':    casos_por_estado,
        'casos_por_tipo': casos_por_tipo,
        'tipo_actual': tipo_filtro,
        'sub_tipo_actual': sub_tipo_filtro,
        'view_type': view_type,
        'tipos': tipos,
        'sub_tipos': SubTipoCaso.objects.filter(tipo_caso__agencia=agencia),
    }
    return render(request, 'crm/funnel.html', context)


# ─────────────────────────────────────────────────────────────────────────────
#  CLIENTE: PORTAL
# ─────────────────────────────────────────────────────────────────────────────
@login_required
def client_portal(request):
    casos = Caso.objects.filter(beneficiario_principal=request.user).order_by('-fecha_apertura')
    
    # Support multiple cases for the same client: select via GET parameter if provided
    caso_pk = request.GET.get('c')
    if caso_pk:
        caso_actual = get_object_or_404(Caso, pk=caso_pk, beneficiario_principal=request.user)
    else:
        caso_actual = casos.first()

    agencia = caso_actual.agencia if caso_actual else None

    config = ConfiguracionMensajes.get_config(agencia) if agencia else None
    # Identificar caso destino para mensajes (siempre el principal)
    caso_destino_mensajes = caso_actual.caso_principal if caso_actual and caso_actual.caso_principal else caso_actual

    mensajes_periodo = 0
    puede_enviar_mensaje = True

    if caso_actual and config:
        # Los mensajes se cuentan contra el caso destino (el principal)
        mensajes_periodo = MensajeCliente.mensajes_periodo_count(request.user, caso_destino_mensajes)
        puede_enviar_mensaje = mensajes_periodo < config.limite
    doc_form = DocumentoClienteForm()
    msg_form = MensajeClienteForm()

    if request.method == 'POST':
        action = request.POST.get('action')
        
        if action == 'request_deletion':
            request.user.profile.solicita_eliminacion = True
            request.user.profile.save()
            messages.success(request, '✅ Solicitud enviada. Tu preparador ha sido notificado y procesará la eliminación pronto.')
            return redirect('client_portal')

        if caso_actual:
            if action == 'upload_doc':
                doc_form = DocumentoClienteForm(request.POST, request.FILES)
                if doc_form.is_valid():
                    doc = doc_form.save(commit=False)
                    doc.caso = caso_actual
                    cat_cliente, _ = CategoriaDocumento.objects.get_or_create(
                        agencia=agencia, 
                        nombre='Subido por Cliente'
                    )
                    doc.categoria = cat_cliente
                    doc.user_can_view = True
                    doc.save()
                    messages.success(request, '✅ Tu documento fue enviado correctamente al preparador.')
                    return redirect('client_portal')
                else:
                    messages.error(request, '⚠️ Hubo un error al subir el archivo. Verifica los datos.')

            elif action == 'send_message':
                if not puede_enviar_mensaje:
                    periodo_label = config.get_periodo_display().lower()
                    messages.error(
                        request,
                        f'⛔ Has alcanzado el límite de {config.limite} mensajes {periodo_label}. '
                        'Intenta más tarde.'
                    )
                else:
                    msg_form = MensajeClienteForm(request.POST)
                    if msg_form.is_valid():
                        msg = msg_form.save(commit=False)
                        # El mensaje siempre se vincula al caso principal
                        msg.caso = caso_destino_mensajes
                        msg.remitente = request.user
                        msg.save()
                        messages.success(request, '💬 Tu mensaje fue enviado al preparador.')
                        return redirect(f"{request.path}?c={caso_actual.pk}")

    documentos_visibles = []
    documentos_entrevista = []
    if caso_actual:
        documentos_visibles = caso_actual.documentos.filter(user_can_view=True, llevar_a_entrevista=False).order_by('-fecha_subida')
        documentos_entrevista = caso_actual.documentos.filter(llevar_a_entrevista=True).order_by('-fecha_subida')
        # Los mensajes siempre se cargan del caso destino (principal)
        mensajes_del_caso = caso_destino_mensajes.mensajes.all()
    else:
        mensajes_del_caso = MensajeCliente.objects.none()

    context = {
        'casos': casos,
        'caso_actual': caso_actual,
        'doc_form': doc_form,
        'msg_form': msg_form,
        'documentos_visibles': documentos_visibles,
        'documentos_entrevista': documentos_entrevista,
        'mensajes_del_caso': mensajes_del_caso,
        'mensajes_periodo': mensajes_periodo,
        'limite_mensajes': config.limite if config else 0,
        'periodo_label': config.get_periodo_display() if config else 'N/A',
        'puede_enviar_mensaje': puede_enviar_mensaje,
        'respuestas_formularios': caso_actual.respuestas_formularios.all() if caso_actual else [],
        'categorias_documentos': CategoriaDocumento.objects.filter(agencia=agencia) if agencia else [],
    }
    return render(request, 'crm/portal.html', context)


# ─────────────────────────────────────────────────────────────────────────────
#  PREPARADOR: DETALLE DEL CASO
# ─────────────────────────────────────────────────────────────────────────────
@login_required
def case_detail(request, pk):
    profile = request.user.profile
    agencia = profile.agencia
    
    # Security: 
    # 1. Company members see all cases in their agency.
    # 2. Clients should NEVER see the internal case detail view.
    if profile.tipo == 'CLIENTE':
        return redirect(f'/portal/?c={pk}')
    
    caso = get_object_or_404(Caso, pk=pk, agencia=agencia)

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'reply_message':
            contenido = request.POST.get('contenido', '').strip()
            if contenido:
                # Si es un sub-caso, el mensaje de respuesta va al principal
                caso_destino = caso.caso_principal if caso.caso_principal else caso
                MensajeCliente.objects.create(
                    caso=caso_destino,
                    remitente=request.user,
                    contenido=contenido,
                    leido=True,
                )
                messages.success(request, '💬 Respuesta enviada al cliente.')
            else:
                messages.error(request, 'El mensaje no puede estar vacío.')
            return redirect('case_detail', pk=pk)

        elif action == 'update_status':
            actividad_id = request.POST.get('actividad_id')
            nuevo_status = request.POST.get('nuevo_status')
            VALID_STATUSES = [s[0] for s in Actividad.STATUS_TAREA]
            if actividad_id and nuevo_status in VALID_STATUSES:
                actividad = get_object_or_404(Actividad, pk=actividad_id, caso=caso)
                actividad.status = nuevo_status
                actividad.save()
                messages.success(request, f'✅ Tarea actualizada a "{actividad.get_status_display()}".')
            return redirect('case_detail', pk=pk)

        elif action == 'add_actualizacion':
            mensaje = request.POST.get('mensaje', '').strip()
            if mensaje:
                ActualizacionCliente.objects.create(caso=caso, mensaje=mensaje)
                messages.success(request, '📋 Actualización publicada. El cliente ya puede verla.')
            else:
                messages.error(request, 'La actualización no puede estar vacía.')
            return redirect('case_detail', pk=pk)

        elif action == 'assign_form':
            formulario_id = request.POST.get('formulario_id')
            if formulario_id:
                formulario = get_object_or_404(Formulario, pk=formulario_id)
                # Check if already assigned
                if not RespuestaFormulario.objects.filter(caso=caso, formulario=formulario).exists():
                    RespuestaFormulario.objects.create(caso=caso, formulario=formulario)
                    messages.success(request, f'📝 Formulario "{formulario.nombre}" asignado al cliente.')
                else:
                    messages.warning(request, 'Este formulario ya está asignado a este caso.')
            return redirect('case_detail', pk=pk)
            
        elif action == 'remove_formulario':
            respuesta_id = request.POST.get('respuesta_id')
            if respuesta_id:
                respuesta = get_object_or_404(RespuestaFormulario, pk=respuesta_id, caso=caso)
                nombre = respuesta.formulario.nombre
                respuesta.delete()
                messages.success(request, f'🗑️ Formulario "{nombre}" eliminado del caso.')
            return redirect('case_detail', pk=pk)

        elif action == 'toggle_cerrar_respuesta':
            respuesta_id = request.POST.get('respuesta_id')
            if respuesta_id:
                respuesta = get_object_or_404(RespuestaFormulario, pk=respuesta_id, caso=caso)
                if respuesta.estado == 'BORRADOR':
                    respuesta.estado = 'ENVIADO'
                    messages.success(request, f'🔒 Formulario "{respuesta.formulario.nombre}" cerrado (ENVIADO).')
                else:
                    respuesta.estado = 'BORRADOR'
                    messages.success(request, f'🔓 Formulario "{respuesta.formulario.nombre}" reabierto (BORRADOR).')
                respuesta.save()
            return redirect('case_detail', pk=pk)
            
        elif action == 'approve_deletion':
            cliente_user = caso.beneficiario_principal
            nombre_cliente = cliente_user.get_full_name() or cliente_user.username
            cliente_user.delete() # This cascades to Profile, Casos, etc.
            messages.success(request, f'✅ Perfil del cliente "{nombre_cliente}" y todos sus datos han sido eliminados de forma permanente.')
            return redirect('dashboard')
            
        elif action == 'update_instructions':
            instrucciones = request.POST.get('instrucciones', '').strip()
            caso.instrucciones_especiales = instrucciones
            caso.save()
            messages.success(request, '📝 Instrucciones generales actualizadas.')
            return redirect('case_detail', pk=pk)

        elif action == 'add_instruction':
            titulo = request.POST.get('titulo', '').strip()
            descripcion = request.POST.get('descripcion', '').strip()
            orden = request.POST.get('orden', 0)
            if titulo:
                InstruccionCaso.objects.create(
                    caso=caso,
                    titulo=titulo,
                    descripcion=descripcion,
                    orden=orden
                )
                messages.success(request, '✅ Instrucción agregada.')
            return redirect('case_detail', pk=pk)

        elif action == 'edit_instruction':
            iid = request.POST.get('instruction_id')
            instr = get_object_or_404(InstruccionCaso, id=iid, caso=caso)
            instr.titulo = request.POST.get('titulo', instr.titulo).strip()
            instr.descripcion = request.POST.get('descripcion', instr.descripcion).strip()
            instr.orden = request.POST.get('orden', instr.orden)
            instr.save()
            messages.success(request, '✅ Instrucción actualizada.')
            return redirect('case_detail', pk=pk)

        elif action == 'delete_instruction':
            iid = request.POST.get('instruction_id')
            instr = get_object_or_404(InstruccionCaso, id=iid, caso=caso)
            instr.delete()
            messages.warning(request, '🗑️ Instrucción eliminada.')
            return redirect('case_detail', pk=pk)

        elif action == 'add_instruction_from_template':
            tid = request.POST.get('template_id')
            if tid:
                template = get_object_or_404(PlantillaInstruccion, id=tid, agencia=agencia)
                current_count = caso.instrucciones_lista.count()
                InstruccionCaso.objects.create(
                    caso=caso,
                    titulo=template.nombre,
                    descripcion=template.contenido,
                    orden=current_count + 1
                )
                messages.success(request, f'✅ Se ha agregado la instrucción desde la plantilla "{template.nombre}".')
            return redirect('case_detail', pk=pk)

        elif action == 'toggle_interview_doc':
            doc_id = request.POST.get('doc_id')
            doc = get_object_or_404(Documento, id=doc_id, caso=caso)
            doc.llevar_a_entrevista = not doc.llevar_a_entrevista
            doc.save()
            estado = "marcado para entrevista" if doc.llevar_a_entrevista else "quitado de la lista de entrevista"
            messages.success(request, f'💼 Documento "{doc.nombre_documento}" {estado}.')
            return redirect('case_detail', pk=pk)

        elif action == 'assign_checklist':
            checklist_id = request.POST.get('checklist_id')
            if checklist_id:
                checklist = get_object_or_404(Checklist, pk=checklist_id, agencia=agencia)
                case_checklist = CaseChecklist.objects.create(
                    caso=caso,
                    checklist_template=checklist,
                    nombre=checklist.nombre
                )
                for item in checklist.items.all():
                    CaseChecklistItem.objects.create(
                        case_checklist=case_checklist,
                        texto=item.texto,
                        orden=item.orden
                    )
                messages.success(request, f'✅ Checklist "{checklist.nombre}" asignado al caso.')
            return redirect('case_detail', pk=pk)

        elif action == 'toggle_checklist_item':
            item_id = request.POST.get('item_id')
            if item_id:
                item = get_object_or_404(CaseChecklistItem, pk=item_id, case_checklist__caso=caso)
                item.completado = not item.completado
                item.save()
            return redirect('case_detail', pk=pk)
        
        elif action == 'toggle_chat':
            caso.chat_habilitado = not caso.chat_habilitado
            caso.save()
            estado = "HABILITADO" if caso.chat_habilitado else "DESHABILITADO"
            messages.info(request, f'💬 El chat ha sido {estado} para este caso.')
            return redirect('case_detail', pk=pk)

        elif action == 'add_credencial':
            sitio = request.POST.get('cred_sitio', '').strip()
            usuario = request.POST.get('cred_usuario', '').strip()
            password = request.POST.get('cred_password', '').strip()
            if sitio and usuario:
                Credencial.objects.create(
                    caso=caso,
                    sitio_web=sitio,
                    usuario=usuario,
                    password=password,
                )
                messages.success(request, f'🔐 Credencial para "{sitio}" guardada en la bóveda.')
            else:
                messages.error(request, 'Debes indicar al menos el sitio y el usuario.')
            return redirect('case_detail', pk=pk)

        elif action == 'add_documento':
            doc_form = DocumentoClienteForm(request.POST, request.FILES)
            if doc_form.is_valid():
                doc = doc_form.save(commit=False)
                doc.caso = caso
                cat_id = request.POST.get('categoria')
                if cat_id:
                    doc.categoria = get_object_or_404(CategoriaDocumento, id=cat_id, agencia=agencia)
                doc.user_can_view = request.POST.get('user_can_view') == 'on'
                doc.llevar_a_entrevista = request.POST.get('llevar_a_entrevista') == 'on'
                doc.save()
                messages.success(request, f'📄 Documento "{doc.nombre_documento}" subido correctamente.')
            else:
                messages.error(request, 'Error al subir el documento. Verifica los campos.')
            return redirect('case_detail', pk=pk)

        elif action == 'edit_documento':
            doc_id = request.POST.get('doc_id')
            doc = get_object_or_404(Documento, id=doc_id, caso=caso)
            doc.nombre_documento = request.POST.get('nombre_documento', doc.nombre_documento).strip()
            cat_id = request.POST.get('categoria')
            if cat_id:
                doc.categoria = get_object_or_404(CategoriaDocumento, id=cat_id, agencia=agencia)
            doc.user_can_view = request.POST.get('user_can_view') == 'on'
            doc.save()
            messages.success(request, f'✅ Documento "{doc.nombre_documento}" actualizado.')
            return redirect('case_detail', pk=pk)

        elif action == 'delete_documento':
            doc_id = request.POST.get('doc_id')
            doc = get_object_or_404(Documento, id=doc_id, caso=caso)
            nombre = doc.nombre_documento
            doc.delete()
            messages.warning(request, f'🗑️ Documento "{nombre}" eliminado.')
            return redirect('case_detail', pk=pk)

        elif action == 'add_tarea':
            titulo_tarea = request.POST.get('titulo_tarea', '').strip()
            detalle_tarea = request.POST.get('detalle_tarea', '').strip()
            fecha_programada = request.POST.get('fecha_programada') or None
            fecha_vencimiento = request.POST.get('fecha_vencimiento') or None
            prioridad_alta = request.POST.get('prioridad_alta') == 'on'
            if titulo_tarea:
                Actividad.objects.create(
                    caso=caso,
                    titulo=titulo_tarea,
                    detalle=detalle_tarea,
                    fecha_programada=fecha_programada,
                    fecha_vencimiento=fecha_vencimiento,
                    prioridad_alta=prioridad_alta,
                )
                messages.success(request, f'✅ Tarea "{titulo_tarea}" creada.')
            else:
                messages.error(request, 'El título de la tarea es obligatorio.')
            return redirect('case_detail', pk=pk)

        elif action == 'edit_case':
            form = CasoEditarForm(request.POST, agencia=agencia)
            if form.is_valid():
                caso.titulo = form.cleaned_data['titulo']
                caso.status_actual = form.cleaned_data['status_actual']
                caso.tipo = form.cleaned_data['tipo']
                caso.sub_tipo = form.cleaned_data['sub_tipo']
                caso.preparador = form.cleaned_data['preparador']
                caso.save()
                messages.success(request, '✅ Detalles del caso actualizados.')
            else:
                messages.error(request, 'No se pudo actualizar el caso. Verifica los campos.')
            return redirect('case_detail', pk=pk)

        elif action == 'add_derivado':
            nombre = request.POST.get('nombre', '').strip()
            apellido = request.POST.get('apellido', '').strip()
            telefono = request.POST.get('telefono', '').strip()
            email = request.POST.get('email', '').strip()
            if nombre and apellido:
                Derivado.objects.create(
                    caso=caso,
                    nombre=nombre,
                    apellido=apellido,
                    telefono=telefono,
                    email=email,
                )
                messages.success(request, f'👨‍👩‍👧‍👦 Familiar "{nombre} {apellido}" agregado al caso.')
            else:
                messages.error(request, 'Nombre y Apellido son obligatorios.')
            return redirect('case_detail', pk=pk)

        elif action == 'edit_derivado':
            derivado_id = request.POST.get('derivado_id')
            derivado = get_object_or_404(Derivado, pk=derivado_id, caso=caso)
            derivado.nombre = request.POST.get('nombre', '').strip()
            derivado.apellido = request.POST.get('apellido', '').strip()
            derivado.telefono = request.POST.get('telefono', '').strip()
            derivado.email = request.POST.get('email', '').strip()
            derivado.save()
            messages.success(request, f'✅ Familiar "{derivado.nombre}" actualizado.')
            return redirect('case_detail', pk=pk)

        elif action == 'delete_derivado':
            derivado_id = request.POST.get('derivado_id')
            derivado = get_object_or_404(Derivado, pk=derivado_id, caso=caso)
            nombre_del = derivado.nombre
            derivado.delete()
            messages.warning(request, f'🗑️ Familiar "{nombre_del}" eliminado del caso.')
            return redirect('case_detail', pk=pk)

        elif action == 'create_derivado_case':
            derivado_id = request.POST.get('derivado_id')
            tipo_id = request.POST.get('tipo_id')
            sub_tipo_id = request.POST.get('sub_tipo_id')
            
            derivado = get_object_or_404(Derivado, pk=derivado_id, caso=caso)
            
            # Verificar si ya tiene un caso
            if Caso.objects.filter(derivado=derivado).exists():
                messages.warning(request, f'Este familiar ya tiene un caso asignado.')
                return redirect('case_detail', pk=pk)
            
            # Crear el nuevo caso
            nuevo_caso = Caso.objects.create(
                agencia=agencia,
                titulo=f"{derivado.nombre} {derivado.apellido} - {derivado.caso.titulo}",
                tipo_id=tipo_id,
                sub_tipo_id=sub_tipo_id,
                beneficiario_principal=caso.beneficiario_principal,
                preparador=caso.preparador,
                status_actual=caso.status_actual, # Podría empezar en el mismo estado o el primero de la agencia
                caso_principal=caso,
                derivado=derivado
            )
            messages.success(request, f'✅ Caso individual creado para {derivado.nombre}.')
            return redirect('case_detail', pk=nuevo_caso.pk)

    # Marcar mensajes del cliente como leídos (siempre en el principal)
    caso_para_mensajes = caso.caso_principal if caso.caso_principal else caso
    caso_para_mensajes.mensajes.filter(leido=False, remitente=caso.beneficiario_principal).update(leido=True)

    act_form = ActualizacionForm()
    team_user_ids = UserProfile.objects.filter(agencia=agencia, tipo='MIEMBRO').values_list('user_id', flat=True)
    preparadores = User.objects.filter(id__in=team_user_ids)
    estados = CaseStatus.objects.filter(agencia=agencia).order_by('orden')

    context = {
        'caso': caso,
        'esta_archivado': caso.esta_archivado,
        'actividades': caso.actividades.all(),
        'documentos': caso.documentos.all().order_by('-fecha_subida'),
        'derivados': caso.derivados.all(),
        'credenciales': caso.credenciales.all(),
        'actualizaciones': caso.actualizaciones.all(),
        'mensajes': caso.mensajes.all(),
        'status_choices': Actividad.STATUS_TAREA,
        'act_form': act_form,
        'formularios_disponibles': Formulario.objects.filter(agencia=agencia, activo=True),
        'respuestas_formularios': caso.respuestas_formularios.all(),
        'checklists_disponibles': Checklist.objects.filter(agencia=agencia),
        'checklists_asignados': caso.checklists_asignados.all().prefetch_related('items'),
        'tipos_choices': TipoCaso.objects.filter(agencia=agencia),
        'sub_tipos_choices': SubTipoCaso.objects.filter(tipo_caso__agencia=agencia),
        'preparadores': preparadores,
        'estados': estados,
        'caso_editar_form': CasoEditarForm(initial={
            'titulo': caso.titulo,
            'status_actual': caso.status_actual,
            'tipo': caso.tipo,
            'sub_tipo': caso.sub_tipo,
            'preparador': caso.preparador,
        }, agencia=agencia),
        'categorias_documentos': CategoriaDocumento.objects.filter(agencia=agencia),
        'plantillas_instrucciones': PlantillaInstruccion.objects.filter(agencia=agencia),
        'instrucciones_lista': caso.instrucciones_lista.all(),
    }
    return render(request, 'crm/case_detail.html', context)

@login_required
def archive_case(request, pk):
    profile = request.user.profile
    if profile.tipo != 'MIEMBRO':
        return redirect('client_portal')
    
    agencia = request.user.profile.agencia
    caso = get_object_or_404(Caso, pk=pk, agencia=agencia)
    
    if request.method == 'POST':
        if not caso.esta_archivado:
            caso.esta_archivado = True
            caso.save()
            messages.success(request, f"📦 Caso '{caso.titulo}' archivado correctamente. No contará en el límite de su plan.")
        return redirect('dashboard')
    
    return render(request, 'crm/archive_confirm.html', {'caso': caso})


@login_required
def logout_view(request):
    is_demo = getattr(request.user.profile, 'is_demo', False)
    if is_demo:
        from django.core.management import call_command
        call_command('setup_demo')
    logout(request)
    return redirect('dashboard')


def checkout_session(request, plan_key):
    """Crea una sesión de Stripe Checkout para el plan seleccionado."""
    import stripe
    from .models import StripeConfig
    
    if request.user.is_authenticated and request.user.profile.tipo != 'MIEMBRO':
        return redirect('client_portal')

    agencia = getattr(request.user.profile, 'agencia', None) if hasattr(request.user, 'profile') else None
    config = StripeConfig.get_config()
    
    if not config.secret_key:
        messages.error(request, "Stripe no está configurado en el admin.")
        return redirect('pricing')
        
    stripe.api_key = config.secret_key
    
    from .constants import PLAN_DETAILS
    plan = PLAN_DETAILS.get(plan_key)
    if not plan or plan_key == 'ENTERPRISE':
        return redirect('pricing')

    # En una implementación real, tendríamos IDs de precios de Stripe en constants o DB
    # Para esta demo, usamos el nombre y precio dinámico
    try:
        session = stripe.checkout.Session.create(
            payment_method_types=['card'],
            line_items=[{
                'price_data': {
                    'currency': 'usd',
                    'product_data': {
                        'name': f"Plan {plan_key} - Visa Power CRM",
                    },
                    'unit_amount': int(plan['precio'] * 100),
                    'recurring': {'interval': 'month'},
                },
                'quantity': 1,
            }],
            mode='subscription',
            success_url=request.build_absolute_uri('/') + '?success=true',
            cancel_url=request.build_absolute_uri('/pricing/') + '?cancel=true',
            customer_email=request.user.email if request.user.is_authenticated else None,
            metadata={
                'agencia_id': agencia.id if agencia else 'NEW_AGENCY', 
                'plan': plan_key,
                'user_id': request.user.id if request.user.is_authenticated else 'GUEST'
            }
        )
        return redirect(session.url, code=303)
    except Exception as e:
        messages.error(request, f"Error al contactar con Stripe: {str(e)}")
        return redirect('pricing')

from django.http import JsonResponse
import logging
logger = logging.getLogger(__name__)

@login_required
def validar_acceso_credencial(request, pk):
    """Valida la clave del Preparador antes de entregar el password desencriptado."""
    if not hasattr(request.user, 'profile'):
        return JsonResponse({'status': 'error', 'message': 'Sin agencia'}, status=403)
        
    agencia = request.user.profile.agencia
    if request.method == 'POST' and request.user.profile.tipo == 'MIEMBRO':
        password_preparador = request.POST.get('password_preparador')
        if request.user.check_password(password_preparador):
            credencial = get_object_or_404(Credencial, pk=pk, caso__agencia=agencia)
            decrypted_pass = credencial.get_password()
            
            # Log de auditoría
            logger.info(f"AUDITORÍA: El usuario {request.user.username} accedió a la credencial {credencial.sitio_web} del caso {credencial.caso.id}")
            
            return JsonResponse({'status': 'ok', 'password': decrypted_pass})
        else:
            return JsonResponse({'status': 'error', 'message': 'Contraseña incorrecta'}, status=403)
    
    return JsonResponse({'status': 'error', 'message': 'Método no permitido'}, status=405)

@login_required
def global_settings(request):
    """View to manage agency-specific settings: checklists, forms, status, limits and team."""
    profile = request.user.profile
    if profile.tipo != 'MIEMBRO':
        return redirect('client_portal')
    
    agencia = profile.agencia
    
    # Forms from both apps
    from .forms import (
        ChecklistForm, ChecklistItemForm, CaseStatusForm, ConfigMensajesForm, 
        PreparadorForm, TipoCasoForm, SubTipoCasoForm, CategoriaDocumentoForm,
        PlantillaInstruccionForm
    )
    from formularios.forms import FormularioForm, SeccionForm, PreguntaForm
    from formularios.models import Formulario, Seccion, Pregunta
    from .models import UserProfile, TipoCaso, SubTipoCaso, CategoriaDocumento
    
    # ─────────────────────────────────────────────────────────────────────────────
    #  HANDLING POST ACTIONS
    # ─────────────────────────────────────────────────────────────────────────────
    if request.method == 'POST':
        action = request.POST.get('action')
        
        # --- Checklist ---
        if action == 'add_checklist':
            form = ChecklistForm(request.POST)
            if form.is_valid():
                checklist = form.save(commit=False)
                checklist.agencia = agencia
                checklist.save()
                messages.success(request, f'✅ Plantilla "{checklist.nombre}" creada.')
        
        elif action == 'add_checklist_item':
            cid = request.POST.get('checklist_id')
            checklist = get_object_or_404(Checklist, id=cid, agencia=agencia)
            form = ChecklistItemForm(request.POST)
            if form.is_valid():
                item = form.save(commit=False)
                item.checklist = checklist
                item.save()
                messages.success(request, '✅ Ítem agregado a la plantilla.')
        
        # --- Plantillas de Instrucciones ---
        elif action == 'add_plantilla':
            form = PlantillaInstruccionForm(request.POST)
            if form.is_valid():
                plantilla = form.save(commit=False)
                plantilla.agencia = agencia
                plantilla.save()
                messages.success(request, f'✅ Plantilla "{plantilla.nombre}" creada.')

        elif action == 'edit_plantilla':
            pid = request.POST.get('plantilla_id')
            plantilla = get_object_or_404(PlantillaInstruccion, id=pid, agencia=agencia)
            form = PlantillaInstruccionForm(request.POST, instance=plantilla)
            if form.is_valid():
                form.save()
                messages.success(request, f'✅ Plantilla "{plantilla.nombre}" actualizada.')

        elif action == 'delete_plantilla':
            pid = request.POST.get('plantilla_id')
            plantilla = get_object_or_404(PlantillaInstruccion, id=pid, agencia=agencia)
            nombre_p = plantilla.nombre
            plantilla.delete()
            messages.warning(request, f'🗑️ Plantilla "{nombre_p}" eliminada.')

         # --- Case Status ---
        elif action == 'add_status':
            form = CaseStatusForm(request.POST)
            if form.is_valid():
                status = form.save(commit=False)
                status.agencia = agencia
                status.save()
                messages.success(request, f'✅ Estado "{status.nombre}" agregado.')
        
        # --- Config Messages ---
        elif action == 'update_config_mensajes':
            config = ConfiguracionMensajes.get_config(agencia)
            form = ConfigMensajesForm(request.POST, instance=config)
            if form.is_valid():
                form.save()
                messages.success(request, '✅ Configuración de mensajes actualizada.')
        
        # --- Team / Preparadores ---
        elif action == 'add_preparador':
            form = PreparadorForm(request.POST)
            if form.is_valid():
                from django.contrib.auth.models import User
                u = User.objects.create_user(
                    username=form.cleaned_data['username'],
                    email=form.cleaned_data['email'],
                    password=form.cleaned_data['password'],
                    first_name=form.cleaned_data['first_name'],
                    last_name=form.cleaned_data['last_name']
                )
                UserProfile.objects.create(
                    user=u,
                    agencia=agencia,
                    tipo='MIEMBRO',
                    es_admin_agencia=form.cleaned_data['es_admin']
                )
                messages.success(request, f'✅ Preparador "{u.username}" registrado.')
        
        # --- Forms (formularios app) ---
        elif action == 'add_formulario':
            form = FormularioForm(request.POST)
            if form.is_valid():
                formulario_obj = form.save(commit=False)
                formulario_obj.agencia = agencia
                formulario_obj.save()
                messages.success(request, '✅ Molde de formulario creado.')

        # --- Case Types ---
        elif action == 'add_tipo_caso':
            form = TipoCasoForm(request.POST)
            if form.is_valid():
                tc = form.save(commit=False)
                tc.agencia = agencia
                tc.save()
                messages.success(request, f'✅ Tipo de caso "{tc.nombre}" creado.')

        elif action == 'add_sub_tipo_caso':
            form = SubTipoCasoForm(request.POST, agencia=agencia)
            if form.is_valid():
                form.save()
                messages.success(request, '✅ Sub-tipo de caso creado.')

        elif action == 'add_categoria_documento':
            form = CategoriaDocumentoForm(request.POST)
            if form.is_valid():
                cd = form.save(commit=False)
                cd.agencia = agencia
                cd.save()
                messages.success(request, f'✅ Categoría "{cd.nombre}" creada.')

        elif action == 'delete_categoria_documento':
            cid = request.POST.get('categoria_id')
            cd = get_object_or_404(CategoriaDocumento, id=cid, agencia=agencia)
            nombre_del = cd.nombre
            cd.delete()
            messages.warning(request, f'🗑️ Categoría "{nombre_del}" eliminada.')

        elif action == 'edit_categoria_documento':
            cid = request.POST.get('categoria_id')
            cd = get_object_or_404(CategoriaDocumento, id=cid, agencia=agencia)
            cd.nombre = request.POST.get('nombre', cd.nombre).strip()
            if cd.nombre:
                cd.save()
                messages.success(request, f'✅ Categoría "{cd.nombre}" actualizada.')

        elif action == 'edit_preparador':
            profile_id = request.POST.get('profile_id')
            p = get_object_or_404(UserProfile, id=profile_id, agencia=agencia)
            u = p.user
            u.first_name = request.POST.get('first_name', u.first_name).strip()
            u.last_name = request.POST.get('last_name', u.last_name).strip()
            u.email = request.POST.get('email', u.email).strip()
            p.es_admin_agencia = request.POST.get('es_admin') == 'on'
            u.save()
            p.save()
            messages.success(request, f'✅ Usuario "{u.username}" actualizado.')

        elif action == 'edit_tipo_caso':
            tid = request.POST.get('tipo_id')
            tc = get_object_or_404(TipoCaso, id=tid, agencia=agencia)
            tc.nombre = request.POST.get('nombre', tc.nombre).strip()
            tc.save()
            messages.success(request, f'✅ Tipo de caso "{tc.nombre}" actualizado.')
        
        elif action == 'edit_sub_tipo_caso':
            sid = request.POST.get('sub_tipo_id')
            st = get_object_or_404(SubTipoCaso, id=sid, tipo_caso__agencia=agencia)
            st.nombre = request.POST.get('nombre', st.nombre).strip()
            st.save()
            messages.success(request, f'✅ Sub-tipo "{st.nombre}" actualizado.')
        
        elif action == 'delete_tipo_caso':
            tid = request.POST.get('tipo_id')
            get_object_or_404(TipoCaso, id=tid, agencia=agencia).delete()
            messages.warning(request, '🗑️ Tipo de caso eliminado.')

        elif action == 'delete_sub_tipo_caso':
            sid = request.POST.get('sub_tipo_id')
            get_object_or_404(SubTipoCaso, id=sid, tipo_caso__agencia=agencia).delete()
            messages.warning(request, '🗑️ Sub-tipo eliminado.')

        return redirect('global_settings')

    # ─────────────────────────────────────────────────────────────────────────────
    #  CONTEXT DATA
    # ─────────────────────────────────────────────────────────────────────────────
    checklists = Checklist.objects.filter(agencia=agencia).prefetch_related('items')
    estados = CaseStatus.objects.filter(agencia=agencia).order_by('orden')
    config_mensajes = ConfiguracionMensajes.get_config(agencia)
    preparadores = UserProfile.objects.filter(agencia=agencia, tipo='MIEMBRO').select_related('user')
    moldes_formularios = Formulario.objects.filter(agencia=agencia)
    categorias_documentos = CategoriaDocumento.objects.filter(agencia=agencia)
    tipos_casos = TipoCaso.objects.filter(agencia=agencia).prefetch_related('subtipos')
    
    context = {
        'checklists': checklists,
        'estados': estados,
        'config_mensajes': config_mensajes,
        'preparadores': preparadores,
        'moldes_formularios': moldes_formularios,
        'tipos_casos': tipos_casos,
        'categorias_documentos': categorias_documentos,
        'plantillas_instrucciones': PlantillaInstruccion.objects.filter(agencia=agencia),
        'plantilla_form': PlantillaInstruccionForm(),
        
        # Forms for modals
        'checklist_form': ChecklistForm(),
        'item_form': ChecklistItemForm(),
        'status_form': CaseStatusForm(),
        'config_form': ConfigMensajesForm(instance=config_mensajes),
        'preparador_form': PreparadorForm(),
        'formulario_form': FormularioForm(),
        'categoria_form': CategoriaDocumentoForm(),
        'tipo_caso_form': TipoCasoForm(),
        'sub_tipo_caso_form': SubTipoCasoForm(agencia=agencia),
    }
    
    return render(request, 'crm/global_settings.html', context)

@login_required
def form_settings(request, pk):
    """View to manage a specific form's sections and questions."""
    profile = request.user.profile
    if profile.tipo != 'MIEMBRO':
        return redirect('client_portal')
    
    from formularios.models import Formulario, Seccion, Pregunta, FormularioSeccion
    from formularios.forms import SeccionForm, PreguntaForm, FormularioSeccionForm, FormularioSeccionVisibilidadForm
    
    agencia = profile.agencia
    formulario = get_object_or_404(Formulario, pk=pk, agencia=agencia)
    
    if request.method == 'POST':
        action = request.POST.get('action')
        
        if action in ('add_seccion', 'edit_seccion'):
            if action == 'add_seccion':
                ultimo = formulario.formularioseccion_set.order_by('-orden').values_list('orden', flat=True).first()
                fs = FormularioSeccion(formulario=formulario, orden=0 if ultimo is None else ultimo + 1)
            else:
                fs = get_object_or_404(
                    formulario.formularioseccion_set.select_related('seccion'),
                    seccion_id=request.POST.get('seccion_id'), seccion__agencia=agencia,
                )

            form = SeccionForm(request.POST, instance=fs.seccion if fs.pk else None)
            condicion = FormularioSeccionVisibilidadForm(request.POST, instance=fs)
            if form.is_valid() and condicion.is_valid():
                with transaction.atomic():
                    seccion = form.save(commit=False)
                    seccion.agencia = agencia
                    seccion.save()
                    condicion.instance.seccion = seccion
                    condicion.save()
                messages.success(request, f'✅ Sección "{seccion.nombre}" guardada.')
            else:
                for formulario_modal in (form, condicion):
                    for campo in formulario_modal:
                        for error in campo.errors:
                            messages.error(request, f'{campo.label}. {error}')
                    for error in formulario_modal.non_field_errors():
                        messages.error(request, error)
        
        elif action == 'assign_seccion':
            form = FormularioSeccionForm(request.POST, agencia=agencia)
            if form.is_valid():
                fs = form.save(commit=False)
                fs.formulario = formulario
                fs.save()
                messages.success(request, '✅ Sección existente asignada.')
        
        elif action == 'add_pregunta':
            sid = request.POST.get('seccion_id')
            seccion = get_object_or_404(Seccion, id=sid, agencia=agencia, formularioseccion__formulario=formulario)
            form = PreguntaForm(request.POST, formulario=formulario, seccion=seccion)
            if form.is_valid():
                pregunta = form.save(commit=False)
                pregunta.seccion = seccion
                pregunta.save()
                messages.success(request, '✅ Pregunta agregada a la sección.')
            else:
                for field, errors in form.errors.items():
                    for error in errors:
                        messages.error(request, f'{form[field].label}. {error}')
        
        elif action == 'edit_pregunta':
            pid = request.POST.get('pregunta_id')
            pregunta = get_object_or_404(
                Pregunta, id=pid, seccion__agencia=agencia, seccion__formularioseccion__formulario=formulario,
            )
            form = PreguntaForm(request.POST, instance=pregunta, formulario=formulario, seccion=pregunta.seccion)
            if form.is_valid():
                form.save()
                messages.success(request, '✅ Pregunta actualizada.')
            else:
                for field, errors in form.errors.items():
                    for error in errors:
                        messages.error(request, f'{form[field].label}. {error}')

        elif action == 'delete_pregunta':
            pid = request.POST.get('pregunta_id')
            pregunta = get_object_or_404(Pregunta, id=pid, seccion__agencia=agencia)
            pregunta.delete()
            messages.warning(request, '🗑️ Pregunta eliminada.')

        elif action == 'delete_seccion':
            fs_id = request.POST.get('fs_id')
            fs = get_object_or_404(FormularioSeccion, id=fs_id, formulario=formulario)
            seccion_nombre = fs.seccion.nombre
            fs.delete()
            messages.warning(request, f'🗑️ Sección "{seccion_nombre}" removida del formulario.')

        return redirect('form_settings', pk=pk)

    secciones_del_formulario = FormularioSeccion.objects.filter(formulario=formulario).select_related(
        'seccion',
    ).prefetch_related('seccion__preguntas')
    todas_las_secciones = Seccion.objects.filter(agencia=agencia)
    
    context = {
        'formulario': formulario,
        'secciones_del_formulario': secciones_del_formulario,
        'todas_las_secciones': todas_las_secciones,
        'seccion_form': SeccionForm(),
        'assign_seccion_form': FormularioSeccionForm(agencia=agencia),
        'pregunta_form': PreguntaForm(formulario=formulario),
        'preguntas_sueltas_origen': PreguntaForm.preguntas_origen(formulario).filter(seccion__isnull=True),
        'tipos_sin_respuesta_simple': PreguntaForm.tipos_sin_respuesta_simple,
    }
    return render(request, 'crm/form_settings.html', context)
