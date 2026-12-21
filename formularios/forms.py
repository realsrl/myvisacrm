from django import forms
from django.db.models import Q

from .models import CondicionVisibilidad, Formulario, Seccion, Pregunta, FormularioSeccion

class FormularioForm(forms.ModelForm):
    class Meta:
        model = Formulario
        fields = ['nombre', 'descripcion', 'activo']
        widgets = {
            'nombre': forms.TextInput(attrs={'class': 'form-control'}),
            'descripcion': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
            'activo': forms.CheckboxInput(attrs={'class': 'form-check-input'})
        }

class SeccionForm(forms.ModelForm):
    class Meta:
        model = Seccion
        fields = ['nombre', 'descripcion', 'repetible', 'activo']
        widgets = {
            'nombre': forms.TextInput(attrs={'class': 'form-control'}),
            'descripcion': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
            'repetible': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'activo': forms.CheckboxInput(attrs={'class': 'form-check-input'})
        }

class CondicionVisibilidadForm(forms.ModelForm):
    tipos_sin_respuesta_simple = ('DIRECCION_US', 'ARCHIVO')
    campos_condicion = ['hide_on_match', 'match_all']

    def __init__(self, *args, formulario, **kwargs):
        super().__init__(*args, **kwargs)
        self.formulario = formulario
        self.origenes = self.preguntas_origen(formulario)

    @classmethod
    def preguntas_origen(cls, formulario):
        return Pregunta.objects.filter(
            Q(formulario=formulario, seccion__isnull=True)
            | Q(seccion__agencia_id=formulario.agencia_id, seccion__formularioseccion__formulario=formulario)
        ).exclude(tipo_dato__in=cls.tipos_sin_respuesta_simple)

    def clean(self):
        cleaned = super().clean()
        widget = forms.MultipleHiddenInput()
        origenes, operadores, valores = (
            widget.value_from_datadict(self.data, self.files, nombre) or []
            for nombre in ('visibility_source', 'visibility_operator', 'visibility_value')
        )
        if 'match_all' not in self.data and 'depends_on' in self.data and not (origenes or operadores or valores):
            if self.instance.pk:
                existentes = list(self.instance.condiciones_visibilidad.values_list('operador', flat=True)[:2])
                if existentes not in ([], [CondicionVisibilidad.Operador.CONTIENE]):
                    raise forms.ValidationError('Recarga el editor antes de cambiar las condiciones de visibilidad.')
            origen = self.data.get('depends_on')
            valor = self.data.get('visibility_text', '')
            if origen or valor:
                origenes, operadores, valores = [origen], [CondicionVisibilidad.Operador.CONTIENE], [valor]
        if len(origenes) != len(operadores) or len(origenes) != len(valores):
            raise forms.ValidationError('Completa o quita cada condición de visibilidad.')

        condiciones = []
        campo_origen = forms.IntegerField(min_value=1, max_value=2**63 - 1)
        for posicion, (origen, operador, valor) in enumerate(zip(origenes, operadores, valores), start=1):
            texto = valor.strip().upper()
            try:
                origen_id = campo_origen.clean(origen)
            except forms.ValidationError as error:
                raise forms.ValidationError(f'Elige una pregunta anterior en la condición {posicion}.') from error
            if operador not in CondicionVisibilidad.Operador.values or not 0 < len(texto) <= 255:
                raise forms.ValidationError(f'En la condición {posicion}, selecciona una comparación y escribe un valor de hasta 255 caracteres.')
            condiciones.append((origen_id, operador, texto))

        if condiciones:
            ids = {origen_id for origen_id, _, _ in condiciones}
            permitidos = self.origenes_validos(cleaned).filter(pk__in=ids).values_list('pk', flat=True)
            if ids.difference(permitidos):
                raise forms.ValidationError('Cada condición debe usar una pregunta anterior del formulario.')
        else:
            cleaned['hide_on_match'] = False
            cleaned['match_all'] = False
        self.condiciones = condiciones
        return cleaned

    def guardar_condiciones(self):
        self.instance.condiciones_visibilidad.all().delete()
        for origen_id, operador, texto in self.condiciones:
            self.instance.condiciones_visibilidad.create(origen_id=origen_id, operador=operador, texto=texto)


class PreguntaForm(CondicionVisibilidadForm):
    class Meta:
        model = Pregunta
        fields = [
            'texto_pregunta', 'ayuda_visual', 'tipo_dato', 'orden', 'es_requerida', 'opciones',
        ] + CondicionVisibilidadForm.campos_condicion
        widgets = {
            'texto_pregunta': forms.TextInput(attrs={'class': 'form-control'}),
            'ayuda_visual': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
            'tipo_dato': forms.Select(attrs={'class': 'form-select'}),
            'orden': forms.NumberInput(attrs={'class': 'form-control'}),
            'es_requerida': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'opciones': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Separar con comas'}),
        }

    def __init__(self, *args, formulario, seccion=None, **kwargs):
        super().__init__(*args, formulario=formulario, **kwargs)
        self.seccion = seccion

    def clean(self):
        cleaned = super().clean()
        orden = cleaned.get('orden')

        if self.instance.pk:
            dependientes = self.instance.condiciones_que_la_usan
            if orden is not None and orden != self.instance.orden and dependientes.filter(
                Q(pregunta__orden__lt=orden) | Q(pregunta__orden=orden, pregunta_id__lt=self.instance.pk),
                pregunta__seccion=self.seccion,
            ).exists():
                self.add_error('orden', 'Esta pregunta debe quedar antes de las preguntas que dependen de ella.')
            if (cleaned.get('tipo_dato') in self.tipos_sin_respuesta_simple
                    and cleaned['tipo_dato'] != self.instance.tipo_dato
                    and dependientes.exists()):
                self.add_error('tipo_dato', 'Hay preguntas o secciones cuya visibilidad depende de esta respuesta.')
        return cleaned

    def origenes_validos(self, cleaned):
        orden = cleaned.get('orden')
        if orden is None:
            return self.origenes.none()
        secciones = list(self.formulario.formularioseccion_set.values_list('seccion_id', flat=True))
        misma_seccion = Q(orden__lt=orden)
        misma_seccion |= Q(orden=orden, pk__lt=self.instance.pk) if self.instance.pk else Q(orden=orden)
        permitidos = self.origenes.filter(
            Q(seccion__isnull=True) | Q(seccion_id__in=secciones[:secciones.index(self.seccion.pk)])
            | (Q(seccion=self.seccion) & misma_seccion)
        )
        if self.instance.pk and orden == self.instance.orden:
            existentes = self.instance.condiciones_visibilidad.values('origen_id')
            permitidos |= Pregunta.objects.filter(pk__in=existentes)
        return permitidos.exclude(pk=self.instance.pk)


class FormularioSeccionVisibilidadForm(CondicionVisibilidadForm):
    class Meta:
        model = FormularioSeccion
        fields = CondicionVisibilidadForm.campos_condicion

    def __init__(self, *args, instance, **kwargs):
        super().__init__(*args, instance=instance, formulario=instance.formulario, **kwargs)

    def origenes_validos(self, cleaned):
        anterior = Q(orden__lt=self.instance.orden)
        if self.instance.pk:
            anterior |= Q(orden=self.instance.orden, pk__lt=self.instance.pk)
        secciones_anteriores = self.formulario.formularioseccion_set.filter(anterior).values('seccion_id')
        return self.origenes.filter(Q(seccion__isnull=True) | Q(seccion__in=secciones_anteriores))


class FormularioSeccionForm(forms.ModelForm):
    class Meta:
        model = FormularioSeccion
        fields = ['seccion', 'orden']
        widgets = {
            'seccion': forms.Select(attrs={'class': 'form-select'}),
            'orden': forms.NumberInput(attrs={'class': 'form-control'})
        }

    def __init__(self, *args, agencia=None, **kwargs):
        super().__init__(*args, **kwargs)
        if agencia:
            self.fields['seccion'].queryset = Seccion.objects.filter(agencia=agencia)
