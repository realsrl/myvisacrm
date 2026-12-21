from django import forms
from django.db.models import Q

from .models import Formulario, Seccion, Pregunta, FormularioSeccion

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
    campos_condicion = ['depends_on', 'visibility_text', 'hide_on_match']

    def __init__(self, *args, formulario, **kwargs):
        super().__init__(*args, **kwargs)
        self.formulario = formulario
        self.fields['depends_on'].queryset = self.preguntas_origen(formulario)

    @classmethod
    def preguntas_origen(cls, formulario):
        return Pregunta.objects.filter(
            Q(formulario=formulario, seccion__isnull=True)
            | Q(seccion__agencia_id=formulario.agencia_id, seccion__formularioseccion__formulario=formulario)
        ).exclude(tipo_dato__in=cls.tipos_sin_respuesta_simple)

    def clean(self):
        cleaned = super().clean()
        origen = cleaned.get('depends_on')
        texto = cleaned.get('visibility_text', '')
        if origen and not texto:
            self.add_error('visibility_text', 'Escribe el texto que debe contener la respuesta.')
        if texto and not origen and 'depends_on' not in self.errors:
            self.add_error('depends_on', 'Selecciona la pregunta que controla la visibilidad.')
        if 'visibility_text' in cleaned:
            cleaned['visibility_text'] = texto.upper()
        if not origen:
            cleaned['hide_on_match'] = False
        return cleaned


class PreguntaForm(CondicionVisibilidadForm):
    class Meta:
        model = Pregunta
        fields = [
            'texto_pregunta', 'ayuda_visual', 'tipo_dato', 'orden', 'es_requerida', 'opciones',
        ] + CondicionVisibilidadForm.campos_condicion
        widgets = {
            'texto_pregunta': forms.TextInput(attrs={'class': 'form-control'}),
            'depends_on': forms.Select(attrs={'class': 'form-select'}),
            'ayuda_visual': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
            'tipo_dato': forms.Select(attrs={'class': 'form-select'}),
            'orden': forms.NumberInput(attrs={'class': 'form-control'}),
            'es_requerida': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'opciones': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Separar con comas'}),
        }

    def __init__(self, *args, formulario, seccion=None, **kwargs):
        super().__init__(*args, formulario=formulario, **kwargs)
        self.seccion = seccion
        origenes = self.fields['depends_on'].queryset | Pregunta.objects.filter(pk=self.instance.depends_on_id)
        self.fields['depends_on'].queryset = origenes.exclude(pk=self.instance.pk).distinct()

    def clean(self):
        cleaned = super().clean()
        origen = cleaned.get('depends_on')
        orden = cleaned.get('orden')

        regla_existente = origen and origen.pk == self.instance.depends_on_id and orden == self.instance.orden
        if origen and orden is not None and not regla_existente and not self._origen_es_anterior(origen, orden):
            self.add_error('depends_on', 'Selecciona una pregunta anterior del mismo formulario.')

        if self.instance.pk:
            dependientes = self.instance.depended_questions
            if orden is not None and orden != self.instance.orden and dependientes.filter(
                Q(orden__lt=orden) | Q(orden=orden, pk__lt=self.instance.pk), seccion=self.seccion,
            ).exists():
                self.add_error('orden', 'Esta pregunta debe quedar antes de las preguntas que dependen de ella.')
            if (cleaned.get('tipo_dato') in self.tipos_sin_respuesta_simple
                    and cleaned['tipo_dato'] != self.instance.tipo_dato
                    and (dependientes.exists() or self.instance.secciones_condicionadas.exists())):
                self.add_error('tipo_dato', 'Hay preguntas o secciones cuya visibilidad depende de esta respuesta.')
        return cleaned

    def _origen_es_anterior(self, origen, orden):
        if origen.seccion_id is None:
            return True
        if origen.seccion_id == self.seccion.pk:
            return (origen.orden, origen.pk) < (orden, self.instance.pk or float('inf'))

        secciones = list(self.formulario.formularioseccion_set.values_list('seccion_id', flat=True))
        return origen.seccion_id in secciones[:secciones.index(self.seccion.pk)]


class FormularioSeccionVisibilidadForm(CondicionVisibilidadForm):
    class Meta:
        model = FormularioSeccion
        fields = CondicionVisibilidadForm.campos_condicion

    def __init__(self, *args, instance, **kwargs):
        super().__init__(*args, instance=instance, formulario=instance.formulario, **kwargs)
        anterior = Q(orden__lt=instance.orden)
        if instance.pk:
            anterior |= Q(orden=instance.orden, pk__lt=instance.pk)
        secciones_anteriores = self.formulario.formularioseccion_set.filter(anterior).values('seccion_id')
        self.fields['depends_on'].queryset = self.fields['depends_on'].queryset.filter(
            Q(seccion__isnull=True) | Q(seccion__in=secciones_anteriores)
        )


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
