import json
from html import escape

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from crm.models import Agencia, Caso, CaseStatus, UserProfile
from .models import CondicionVisibilidad, Formulario, FormularioSeccion, Pregunta, RespuestaFormulario, Seccion


class VisibilidadDeFormulariosTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.agencia, otra_agencia = Agencia.objects.bulk_create([
            Agencia(nombre='Agencia', slug='agencia'),
            Agencia(nombre='Otra agencia', slug='otra-agencia'),
        ])
        cls.usuario = User.objects.create_user(username='preparador')
        UserProfile.objects.create(user=cls.usuario, agencia=cls.agencia)
        cls.formulario = Formulario.objects.create(nombre='Formulario', agencia=cls.agencia)
        inicial = Seccion.objects.create(nombre='Inicial', agencia=cls.agencia)
        cls.seccion = Seccion.objects.create(nombre='Seguimiento', agencia=cls.agencia, repetible=True)
        FormularioSeccion.objects.create(formulario=cls.formulario, seccion=inicial, orden=1)
        FormularioSeccion.objects.create(formulario=cls.formulario, seccion=cls.seccion, orden=2)
        cls.origen = Pregunta.objects.create(seccion=inicial, texto_pregunta='Código previo', tipo_dato='SELECT')
        externa = Seccion.objects.create(nombre='Externa', agencia=otra_agencia)
        cls.ajena = Pregunta.objects.create(seccion=externa, texto_pregunta='Pregunta externa')
        cls.config_url = reverse('form_settings', args=[cls.formulario.pk])

    def crear_pregunta(self, **campos):
        datos = {
            'action': 'add_pregunta', 'seccion_id': self.seccion.pk, 'texto_pregunta': 'Detalle',
            'tipo_dato': 'TEXTAREA', 'orden': 1, 'visibility_source': [self.origen.pk],
            'visibility_operator': ['contains'], 'visibility_value': [' xyz '],
        }
        return self.client.post(self.config_url, {**datos, **campos})

    def test_crea_y_edita_condicion_desde_el_editor(self):
        self.client.force_login(self.usuario)
        editor = self.client.get(self.config_url)
        self.assertContains(editor, 'Inicial · Código previo')
        self.assertNotContains(editor, 'Pregunta externa')
        self.assertRedirects(self.crear_pregunta(), self.config_url)
        pregunta = self.seccion.preguntas.get()
        condicion = pregunta.condiciones_visibilidad.get()
        self.assertEqual(condicion.origen_id, self.origen.pk)
        self.assertEqual(condicion.texto, 'XYZ')
        self.assertFalse(pregunta.hide_on_match)

        self.client.post(self.config_url, {
            'action': 'edit_pregunta', 'pregunta_id': pregunta.pk, 'texto_pregunta': 'Detalle',
            'tipo_dato': 'TEXTAREA', 'orden': 1, 'visibility_source': [self.origen.pk, self.origen.pk],
            'visibility_operator': ['equals', 'contains'], 'visibility_value': ['otro', ' ABC '],
            'hide_on_match': 'true', 'match_all': 'true',
        })
        pregunta.refresh_from_db()
        self.assertEqual(list(pregunta.condiciones_visibilidad.values_list('operador', 'texto')), [
            ('equals', 'OTRO'), ('contains', 'ABC'),
        ])
        self.assertTrue(pregunta.hide_on_match)
        self.assertTrue(pregunta.match_all)
        self.assertContains(self.client.get(self.config_url), "document.getElementById('visibility-condition-row')")

        self.client.post(self.config_url, {
            'action': 'edit_pregunta', 'pregunta_id': pregunta.pk, 'texto_pregunta': 'Cambio desde un editor viejo',
            'tipo_dato': 'TEXTAREA', 'orden': 1, 'depends_on': self.origen.pk, 'visibility_text': 'OTRO',
        })
        pregunta.refresh_from_db()
        self.assertEqual(pregunta.texto_pregunta, 'Detalle')
        self.assertEqual(pregunta.condiciones_visibilidad.count(), 2)

    def test_rechaza_preguntas_externas_posteriores_y_una_condicion_incompleta(self):
        self.client.force_login(self.usuario)
        posterior = Pregunta.objects.create(seccion=self.seccion, texto_pregunta='Posterior', orden=2)
        for campos in (
            {'visibility_source': [self.ajena.pk]},
            {'visibility_source': [posterior.pk]},
            {'visibility_value': [' ']},
            {'visibility_operator': ['contains', 'equals']},
        ):
            with self.subTest(campos=campos):
                self.crear_pregunta(**campos)
                self.assertFalse(self.seccion.preguntas.filter(texto_pregunta='Detalle').exists())

    def test_crea_y_edita_condicion_de_seccion_por_formulario(self):
        self.client.force_login(self.usuario)
        origen = Pregunta.objects.create(seccion=self.seccion, texto_pregunta='Tipo de seguimiento')
        respuesta = self.client.post(self.config_url, {
            'action': 'add_seccion', 'nombre': 'Anexos', 'visibility_source': [origen.pk, self.origen.pk],
            'visibility_operator': ['contains', 'equals'], 'visibility_value': [' abc ', ' activo '],
        })
        self.assertRedirects(respuesta, self.config_url)
        enlace = self.formulario.formularioseccion_set.last()
        self.assertEqual(enlace.seccion.nombre, 'Anexos')
        self.assertEqual(list(enlace.condiciones_visibilidad.values_list('origen_id', 'operador', 'texto')), [
            (origen.pk, 'contains', 'ABC'), (self.origen.pk, 'equals', 'ACTIVO'),
        ])

        otro_formulario = Formulario.objects.create(agencia=self.agencia, nombre='Otro formulario')
        reutilizada = FormularioSeccion.objects.create(formulario=otro_formulario, seccion=enlace.seccion)
        self.client.post(self.config_url, {
            'action': 'edit_seccion', 'seccion_id': enlace.seccion_id, 'nombre': 'Anexos',
            'visibility_source': [self.origen.pk], 'visibility_operator': ['equals'], 'visibility_value': ['xyz'],
            'hide_on_match': 'true',
        })
        enlace.refresh_from_db()
        reutilizada.refresh_from_db()
        self.assertEqual(enlace.condiciones_visibilidad.get().origen_id, self.origen.pk)
        self.assertEqual(enlace.condiciones_visibilidad.get().texto, 'XYZ')
        self.assertTrue(enlace.hide_on_match)
        self.assertFalse(reutilizada.condiciones_visibilidad.exists())

        self.client.post(self.config_url, {
            'action': 'edit_seccion', 'seccion_id': enlace.seccion_id, 'nombre': 'Anexos',
        })
        enlace.refresh_from_db()
        self.assertFalse(enlace.condiciones_visibilidad.exists())
        self.assertFalse(enlace.hide_on_match)

    def test_rechaza_origen_en_la_misma_seccion_en_una_posterior_o_fuera_del_formulario(self):
        self.client.force_login(self.usuario)
        inicial = self.origen.seccion
        for origen in (self.origen, Pregunta.objects.create(seccion=self.seccion, texto_pregunta='Posterior'), self.ajena):
            with self.subTest(origen=origen.pk):
                self.client.post(self.config_url, {
                    'action': 'edit_seccion', 'seccion_id': inicial.pk, 'nombre': 'Cambio inválido',
                    'visibility_source': [origen.pk], 'visibility_operator': ['contains'], 'visibility_value': ['XYZ'],
                })
                inicial.refresh_from_db()
                self.assertEqual(inicial.nombre, 'Inicial')
                self.assertFalse(self.formulario.formularioseccion_set.get(seccion=inicial).condiciones_visibilidad.exists())

    def test_formularios_renderizan_la_condicion_y_recuperan_una_instancia_sin_la_primera_respuesta(self):
        enlace = self.formulario.formularioseccion_set.get(seccion=self.seccion)
        CondicionVisibilidad.objects.create(seccion=enlace, origen=self.origen, texto='ABC < "XYZ"')
        condicionada = Pregunta.objects.create(
            seccion=self.seccion, texto_pregunta='Archivo de respaldo', tipo_dato='ARCHIVO',
            hide_on_match=True, match_all=True,
        )
        CondicionVisibilidad.objects.create(pregunta=condicionada, origen=self.origen, texto='XYZ', operador='equals')
        otra = Pregunta.objects.create(seccion=self.seccion, texto_pregunta='Notas', orden=1)
        caso = Caso.objects.create(
            titulo='Caso de prueba', agencia=self.agencia, beneficiario_principal=self.usuario,
            preparador=self.usuario,
            status_actual=CaseStatus.objects.create(nombre='Nuevo', agencia=self.agencia),
        )
        respuesta = RespuestaFormulario.objects.create(
            caso=caso, formulario=self.formulario, datos={f'q_{otra.pk}_9': 'Respuesta en la instancia nueve'},
        )
        self.client.force_login(self.usuario)
        for url in (
            reverse('formulario_publico', args=[respuesta.token]),
            reverse('formulario_detalle', args=[respuesta.pk]),
        ):
            response = self.client.get(url)
            reglas_seccion = escape(json.dumps([{'source': str(self.origen.pk), 'operator': 'contains', 'text': 'ABC < "XYZ"'}]))
            reglas_pregunta = escape(json.dumps([{'source': str(self.origen.pk), 'operator': 'equals', 'text': 'XYZ'}]))
            self.assertContains(response, f'id="section-{self.seccion.pk}" data-form-section data-repetible="true"'
                                          f' data-visibility-conditions="{reglas_seccion}"')
            self.assertContains(response, f'data-question-id="{condicionada.pk}" data-visibility-conditions="{reglas_pregunta}"'
                                          ' data-hide-on-match data-match-all')
            self.assertContains(response, f'name="q_{otra.pk}_9"')
            self.assertContains(response, 'function updateVisibility()')
