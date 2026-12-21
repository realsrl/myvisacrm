import json

from django import template

register = template.Library()

@register.filter
def visibility_conditions_json(condiciones):
    return json.dumps([
        {'source': str(condicion.origen_id), 'operator': condicion.operador, 'text': condicion.texto}
        for condicion in condiciones or []
    ], ensure_ascii=False)

@register.simple_tag
def section_instance_indices(seccion, datos):
    if not seccion.repetible:
        return [0]

    preguntas = {str(pregunta.pk) for pregunta in seccion.preguntas.all()}
    indices = {0}
    for nombre in datos or {}:
        partes = nombre.split('_', 3)
        if len(partes) >= 3 and partes[0] == 'q' and partes[1] in preguntas and partes[2].isascii() and partes[2].isdecimal():
            indices.add(int(partes[2]))
    return sorted(indices)

@register.filter
def get_item_dynamic(dictionary, key, index=0):
    if not isinstance(dictionary, dict):
        return ""
    full_key = f"q_{key}_{index}"
    return dictionary.get(full_key, "")

@register.filter
def add_index(value, index):
    return f"{value}_{index}"

@register.filter
def add_str(value, arg):
    return str(value) + str(arg)

@register.filter
def has_data_for_index(dictionary, question_id_and_index):
    # This filter check if any key in the dictionary starts with q_{question_id}_{index}
    if not isinstance(dictionary, dict):
        return False
    prefix = f"q_{question_id_and_index}"
    for key in dictionary.keys():
        if key.startswith(prefix):
            return True
    return False

@register.filter
def get_value(dictionary, key):
    if not isinstance(dictionary, dict):
        return ""
    return dictionary.get(key, "")

@register.filter
def split(value, arg):
    return value.split(arg)

@register.filter
def trim(value):
    return value.strip()

