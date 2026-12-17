<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { toast } from '../../toast.ts'
import Icon from '../Icon.vue'
import Modal from '../Modal.vue'
import {
  FIELD_TYPE_OPTIONS,
  ticketError,
  type FormFieldType,
  type TicketCallFn,
  type TicketForm,
  type TicketFormField,
  type TicketsBootstrap
} from './types.ts'

const props = defineProps<{
  data: TicketsBootstrap
  call: TicketCallFn
}>()

const emit = defineEmits<{ reload: [] }>()

const selectedFormId = ref<number | null>(null)
const form = computed<TicketForm | null>(() => props.data.forms.find((f) => f.id === selectedFormId.value) ?? null)

const usedBy = (f: TicketForm) => props.data.options.filter((o) => o.formId === f.id)
const fieldTypeLabel = (t: FormFieldType) => FIELD_TYPE_OPTIONS.find((x) => x.key === t)?.label ?? t
const slugify = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 50) || 'field'
// a Static Select without choices can't be shown in Discord, so the bot leaves it out of the pop-up
const hidden = (f: TicketFormField) => f.fieldType === 'select' && !(f.settings?.options ?? []).length

// ---- Form settings ----
const draft = ref({ name: '', title: '' })
watch(
  form,
  (f) => {
    if (f) draft.value = { name: f.name, title: f.title }
  },
  { immediate: true }
)

async function saveForm(patch: Partial<Pick<TicketForm, 'name' | 'title' | 'enabled' | 'filteringEnabled'>>, msg: string) {
  if (!form.value) return
  const { ok, out } = await props.call(`/forms/${form.value.id}`, 'PUT', patch)
  if (!ok) {
    draft.value = { name: form.value.name, title: form.value.title }
    return toast.error("Couldn't save", ticketError(out))
  }
  if (typeof patch.name === 'string') patch.name = patch.name.replace(/\s+/g, '_')
  Object.assign(form.value, patch)
  draft.value = { name: form.value.name, title: form.value.title }
  toast.success('Saved', msg)
}

function saveText(key: 'name' | 'title') {
  if (!form.value) return
  const value = draft.value[key].trim()
  if (value === form.value[key]) return
  if (!value) {
    draft.value[key] = form.value[key]
    return toast.error("Couldn't save", key === 'name' ? 'The form needs a name.' : 'The pop-up needs a title.')
  }
  saveForm({ [key]: value }, key === 'name' ? 'Form name updated.' : 'Pop-up title updated.')
}

// ---- Create / remove form ----
const creatingForm = ref<{ name: string; title: string; filteringEnabled: boolean } | null>(null)
const deletingForm = ref<TicketForm | null>(null)
const busy = ref(false)

async function submitCreateForm() {
  if (!creatingForm.value) return
  busy.value = true
  const { ok, out } = await props.call('/forms', 'POST', {
    name: creatingForm.value.name.trim(),
    title: creatingForm.value.title.trim() || creatingForm.value.name.trim(),
    filteringEnabled: creatingForm.value.filteringEnabled
  })
  busy.value = false
  if (!ok) return toast.error("Couldn't create form", ticketError(out))
  creatingForm.value = null
  if (out?.id) selectedFormId.value = Number(out.id)
  toast.success('Created', 'Form created. Add up to 5 fields.')
  emit('reload')
}

async function confirmDeleteForm() {
  if (!deletingForm.value) return
  const target = deletingForm.value
  busy.value = true
  const { ok, out } = await props.call(`/forms/${target.id}`, 'DELETE')
  busy.value = false
  if (!ok) return toast.error("Couldn't remove form", ticketError(out))
  deletingForm.value = null
  selectedFormId.value = null
  toast.success('Removed', `Form ${target.name} removed.`)
  emit('reload')
}

// ---- Field editor (a pop-up with its own Save, so a half-made field is never saved) ----
type FieldDraft = {
  label: string
  fieldKey: string
  fieldType: FormFieldType
  required: boolean
  description: string
  placeholder: string
  min_length: string
  max_length: string
  checked_text: string
  unchecked_text: string
  min_values: string
  max_values: string
  options: { label: string; description: string }[]
}

const editing = ref<{ field: TicketFormField | null; d: FieldDraft } | null>(null)

function openField(f: TicketFormField | null) {
  const s = f?.settings ?? {}
  const num = (v: unknown) => (v != null ? String(v) : '')
  editing.value = {
    field: f,
    d: {
      label: f?.label ?? '',
      fieldKey: f?.fieldKey ?? '',
      fieldType: f?.fieldType ?? 'short',
      required: f?.required ?? true,
      description: s.description ?? '',
      placeholder: s.placeholder ?? '',
      min_length: num(s.min_length),
      max_length: num(s.max_length),
      checked_text: s.checked_text ?? '',
      unchecked_text: s.unchecked_text ?? '',
      min_values: num(s.min_values),
      max_values: num(s.max_values),
      options: (s.options ?? []).map((o) => ({ label: o.label, description: o.description ?? '' }))
    }
  }
}

const isText = (t: FormFieldType) => t === 'short' || t === 'long'

// the first thing that stops the field from saving, worded for the person editing it
const fieldError = computed(() => {
  const e = editing.value
  if (!e || !form.value) return ''
  const d = e.d
  if (!d.label.trim()) return 'Give the field a label.'
  const key = d.fieldKey.trim().toLowerCase().replace(/\s+/g, '_')
  if (key && !/^[a-z0-9_]{1,50}$/.test(key)) return 'A key can only have letters, numbers and _.'
  if (key && form.value.fields.some((f) => f.id !== e.field?.id && f.fieldKey === key)) return 'Another field already uses that key.'
  const int = (v: string, lo: number, hi: number) => {
    if (!v.trim()) return null
    const n = Number(v)
    return Number.isInteger(n) && n >= lo && n <= hi ? n : NaN
  }
  if (isText(d.fieldType)) {
    const lo = int(d.min_length, 0, 4000)
    const hi = int(d.max_length, 1, 4000)
    if (Number.isNaN(lo)) return 'Minimum length is a number from 0 to 4000.'
    if (Number.isNaN(hi)) return 'Maximum length is a number from 1 to 4000.'
    if (lo !== null && hi !== null && lo > hi) return "Minimum length can't be more than the maximum."
  }
  if (d.fieldType === 'select') {
    const labels = d.options.map((o) => o.label.trim().toLowerCase()).filter(Boolean)
    if (!labels.length) return 'Add at least 1 choice.'
    if (new Set(labels).size !== labels.length) return 'Two choices have the same label.'
    const lo = int(d.min_values, 0, 25)
    const hi = int(d.max_values, 1, 25)
    if (Number.isNaN(lo)) return 'Minimum choices is a number from 0 to 25.'
    if (Number.isNaN(hi)) return 'Maximum choices is a number from 1 to 25.'
    if ((hi ?? 1) > labels.length) return `Maximum choices can't be more than the ${labels.length} choices.`
    if ((lo ?? 0) > (hi ?? 1)) return "Minimum choices can't be more than the maximum."
  }
  return ''
})

function payload() {
  const d = editing.value!.d
  const settings: Record<string, unknown> = {}
  const num = (v: string) => (v.trim() === '' ? undefined : Number(v))
  if (d.description.trim()) settings.description = d.description.trim()
  if (d.fieldType !== 'checkbox' && d.placeholder.trim()) settings.placeholder = d.placeholder.trim()
  if (isText(d.fieldType)) {
    settings.min_length = num(d.min_length)
    settings.max_length = num(d.max_length)
  } else if (d.fieldType === 'checkbox') {
    if (d.checked_text.trim()) settings.checked_text = d.checked_text.trim()
    if (d.unchecked_text.trim()) settings.unchecked_text = d.unchecked_text.trim()
  } else if (d.fieldType === 'select') {
    settings.options = d.options
      .filter((o) => o.label.trim())
      .map((o) => ({ label: o.label.trim(), description: o.description.trim() || null }))
    settings.min_values = num(d.min_values)
    settings.max_values = num(d.max_values)
  }
  return { label: d.label.trim(), fieldKey: d.fieldKey.trim(), fieldType: d.fieldType, required: d.required, settings }
}

async function saveField() {
  const e = editing.value
  if (!e || !form.value || fieldError.value) return
  busy.value = true
  const path = `/forms/${form.value.id}/fields` + (e.field ? `/${e.field.id}` : '')
  const { ok, out } = await props.call(path, e.field ? 'PUT' : 'POST', payload())
  busy.value = false
  if (!ok) return toast.error(e.field ? "Couldn't save" : "Couldn't add field", ticketError(out))
  toast.success(e.field ? 'Saved' : 'Added', `${e.d.label.trim()} ${e.field ? 'updated' : 'added to the form'}.`)
  editing.value = null
  emit('reload')
}

async function moveField(f: TicketFormField, direction: 'up' | 'down') {
  if (!form.value) return
  const list = form.value.fields
  const i = list.indexOf(f)
  const j = i + (direction === 'up' ? -1 : 1)
  if (j < 0 || j >= list.length) return
  const { ok, out } = await props.call(`/forms/${form.value.id}/fields/${f.id}/move`, 'POST', { direction })
  if (!ok) return toast.error("Couldn't save", ticketError(out))
  ;[list[i], list[j]] = [list[j], list[i]]
}

async function removeField(f: TicketFormField) {
  if (!form.value) return
  const { ok, out } = await props.call(`/forms/${form.value.id}/fields/${f.id}`, 'DELETE')
  if (!ok) return toast.error("Couldn't remove field", ticketError(out))
  form.value.fields.splice(form.value.fields.indexOf(f), 1)
  toast.success('Removed', `${f.label} removed.`)
}

const previewFields = computed(() => (form.value?.fields ?? []).filter((f) => !hidden(f)))
</script>

<template>
  <template v-if="!form">
    <div class="shead spread">
      <h2>Forms <span class="hcount">{{ data.forms.length }}/25</span></h2>
      <button
        type="button"
        class="pill sm light"
        :disabled="data.forms.length >= 25"
        @click="creatingForm = { name: '', title: '', filteringEnabled: false }"
      >
        <Icon name="plus" />Add form
      </button>
    </div>

    <div v-if="!data.forms.length" class="box empty">
      <span class="eicon"><Icon name="logs" /></span>
      <strong>No forms yet</strong>
      <p class="m">A form is a pop-up with up to 5 questions that members fill in before their ticket opens.</p>
    </div>

    <div v-else class="box stable">
      <div class="sthead fcols"><span>Form</span><span>Fields</span><span>Used by</span><span>State</span></div>
      <button v-for="f in data.forms" :key="f.id" type="button" class="strow fcols" @click="selectedFormId = f.id">
        <span class="fname">
          <b>{{ f.name }}</b>
          <small class="m">{{ f.title }}</small>
        </span>
        <span>{{ f.fields.length }}/5</span>
        <span class="m fused">{{ usedBy(f).length ? usedBy(f).map((o) => o.label).join(', ') : 'Not attached' }}</span>
        <span class="cbadge" :class="f.enabled ? 'soft' : 'hard'">{{ f.enabled ? 'On' : 'Off' }}</span>
      </button>
    </div>
  </template>

  <template v-else>
    <button type="button" class="pill sm" @click="selectedFormId = null"><Icon name="back" />All forms</button>
    <div class="crowhead fhead">
      <span>
        <b class="ttitle">{{ form.name }}</b>
        <small v-if="usedBy(form).length" class="m">Used by {{ usedBy(form).map((o) => o.label).join(', ') }}</small>
        <small v-else class="m">Not attached to an option yet. Attach it in the Options tab.</small>
      </span>
      <button type="button" class="pill sm dangerpill" @click="deletingForm = form">Remove</button>
    </div>

    <div class="flay">
      <div class="fmain">
        <h2 class="shead csec">Form</h2>
        <div class="box gcard">
          <div class="gpair">
            <div class="grow">
              <b>Name</b>
              <small>How the form is listed here.</small>
              <input
                v-model="draft.name"
                class="field"
                maxlength="50"
                aria-label="Form name"
                @blur="saveText('name')"
                @keyup.enter="($event.target as HTMLInputElement).blur()"
              />
            </div>
            <div class="grow">
              <b>Title</b>
              <small>The top of the pop-up.</small>
              <input
                v-model="draft.title"
                class="field"
                maxlength="45"
                aria-label="Pop-up title"
                @blur="saveText('title')"
                @keyup.enter="($event.target as HTMLInputElement).blur()"
              />
            </div>
          </div>
          <div class="grow gline">
            <span>
              <b>Enabled</b>
              <small>Off, tickets open without the pop-up.</small>
            </span>
            <button
              type="button"
              role="switch"
              class="switch"
              :aria-checked="form.enabled"
              aria-label="Enabled"
              @click="saveForm({ enabled: !form.enabled }, form.enabled ? 'Form turned off.' : 'Form turned on.')"
            />
          </div>
          <div class="grow gline">
            <span>
              <b>Filtering</b>
              <small>The server's AutoMod keyword rules check text answers first. bloob needs Manage Server.</small>
            </span>
            <button
              type="button"
              role="switch"
              class="switch"
              :aria-checked="form.filteringEnabled"
              aria-label="Filtering"
              @click="saveForm({ filteringEnabled: !form.filteringEnabled }, form.filteringEnabled ? 'Filtering turned off.' : 'Filtering turned on.')"
            />
          </div>
        </div>

        <div class="shead spread csec">
          <h2>Fields <span class="hcount">{{ form.fields.length }}/5</span></h2>
          <button type="button" class="pill sm light" :disabled="form.fields.length >= 5" @click="openField(null)">
            <Icon name="plus" />Add field
          </button>
        </div>

        <div v-if="form.fields.length" class="box stable">
          <div v-for="(f, i) in form.fields" :key="f.id" class="strow ffield" @click="openField(f)">
            <span class="fnum">{{ i + 1 }}</span>
            <span class="fname">
              <b>{{ f.label }}</b>
              <small class="m">{{ fieldTypeLabel(f.fieldType) }} · {{ f.required ? 'Required' : 'Optional' }} · <code>{{ f.fieldKey }}</code></small>
              <small v-if="hidden(f)" class="fwarn"><Icon name="alert" />No choices yet, so members don't see it.</small>
            </span>
            <span class="fbtns" @click.stop>
              <button type="button" class="iconbtn" :disabled="i === 0" aria-label="Move up" @click="moveField(f, 'up')">↑</button>
              <button type="button" class="iconbtn" :disabled="i === form.fields.length - 1" aria-label="Move down" @click="moveField(f, 'down')">↓</button>
              <button type="button" class="iconbtn" :aria-label="`Edit ${f.label}`" @click="openField(f)"><Icon name="pencil" /></button>
              <button type="button" class="rowx" :aria-label="`Remove ${f.label}`" @click="removeField(f)">×</button>
            </span>
          </div>
        </div>
        <div v-else class="box empty">
          <span class="eicon"><Icon name="sliders" /></span>
          <strong>No fields</strong>
          <p class="m">Without fields the pop-up is skipped. Add up to 5 questions.</p>
        </div>
      </div>

      <aside class="fprev">
        <h2 class="shead csec">Preview</h2>
        <div class="dm" aria-label="What members see">
          <div class="dmhead"><b>{{ form.title }}</b><span aria-hidden="true">×</span></div>
          <div v-if="!previewFields.length" class="dmnone">No fields to show. The ticket opens straight away.</div>
          <div v-for="f in previewFields" :key="f.id" class="dmfield">
            <div class="dmlabel">{{ f.label }}<i v-if="f.required">*</i></div>
            <div v-if="f.settings?.description" class="dmdesc">{{ f.settings.description }}</div>
            <div v-if="f.fieldType === 'long'" class="dmin tall">{{ f.settings?.placeholder }}</div>
            <div v-else-if="f.fieldType === 'checkbox'" class="dmcheck"><span /></div>
            <div v-else-if="f.fieldType === 'short'" class="dmin">{{ f.settings?.placeholder }}</div>
            <div v-else class="dmin dmsel">
              {{ f.settings?.placeholder || (f.fieldType === 'select' ? 'Make a selection' : `Select a ${fieldTypeLabel(f.fieldType).split(' ')[0].toLowerCase()}`) }}
              <Icon name="chevron" />
            </div>
          </div>
          <div class="dmfoot"><span>Cancel</span><span class="dmsubmit">Submit</span></div>
        </div>
      </aside>
    </div>
  </template>

  <Modal
    v-if="editing && form"
    :title="editing.field ? 'Edit field' : 'Add field'"
    :sub="editing.field ? editing.field.label : `Question ${form.fields.length + 1} of 5 in ${form.title}.`"
    :action="editing.field ? 'Save' : 'Add field'"
    :busy="busy"
    :disabled="!!fieldError"
    @close="editing = null"
    @submit="saveField"
  >
    <label class="flabel">Type</label>
    <div class="ftypes" role="radiogroup" aria-label="Field type">
      <button
        v-for="t in FIELD_TYPE_OPTIONS"
        :key="t.key"
        type="button"
        role="radio"
        class="ftype"
        :aria-checked="editing.d.fieldType === t.key"
        @click="editing.d.fieldType = t.key"
      >
        {{ t.label }}
      </button>
    </div>

    <label class="flabel">Label</label>
    <input v-model="editing.d.label" class="field mfield" maxlength="45" placeholder="What's your order number?" />

    <label class="flabel">Description</label>
    <input v-model="editing.d.description" class="field mfield" maxlength="100" placeholder="A short hint under the label" />

    <template v-if="editing.d.fieldType !== 'checkbox'">
      <label class="flabel">Placeholder</label>
      <input v-model="editing.d.placeholder" class="field mfield" maxlength="100" placeholder="Grey text inside the empty field" />
    </template>

    <template v-if="isText(editing.d.fieldType)">
      <div class="fpair">
        <div>
          <label class="flabel">Minimum length</label>
          <input v-model="editing.d.min_length" class="field mfield" inputmode="numeric" maxlength="4" placeholder="0" />
        </div>
        <div>
          <label class="flabel">Maximum length</label>
          <input v-model="editing.d.max_length" class="field mfield" inputmode="numeric" maxlength="4" placeholder="4000" />
        </div>
      </div>
    </template>

    <template v-else-if="editing.d.fieldType === 'checkbox'">
      <div class="fpair">
        <div>
          <label class="flabel">Answer when ticked</label>
          <input v-model="editing.d.checked_text" class="field mfield" maxlength="100" placeholder="Yes" />
        </div>
        <div>
          <label class="flabel">Answer when not ticked</label>
          <input v-model="editing.d.unchecked_text" class="field mfield" maxlength="100" placeholder="No" />
        </div>
      </div>
    </template>

    <template v-else-if="editing.d.fieldType === 'select'">
      <div class="flabel fopthead">
        <span>Choices <span class="hcount">{{ editing.d.options.length }}/25</span></span>
        <button
          type="button"
          class="pill sm"
          :disabled="editing.d.options.length >= 25"
          @click="editing.d.options.push({ label: '', description: '' })"
        >
          <Icon name="plus" />Add choice
        </button>
      </div>
      <div v-for="(o, i) in editing.d.options" :key="i" class="fopt">
        <input v-model="o.label" class="field mfield" maxlength="100" placeholder="Label" :aria-label="`Choice ${i + 1} label`" />
        <input v-model="o.description" class="field mfield" maxlength="100" placeholder="Description" :aria-label="`Choice ${i + 1} description`" />
        <button type="button" class="rowx" :aria-label="`Remove choice ${i + 1}`" @click="editing.d.options.splice(i, 1)">×</button>
      </div>
      <div class="fpair">
        <div>
          <label class="flabel">Minimum choices</label>
          <input v-model="editing.d.min_values" class="field mfield" inputmode="numeric" maxlength="2" placeholder="1" />
        </div>
        <div>
          <label class="flabel">Maximum choices</label>
          <input v-model="editing.d.max_values" class="field mfield" inputmode="numeric" maxlength="2" placeholder="1" />
        </div>
      </div>
    </template>

    <label class="flabel">Key</label>
    <input v-model="editing.d.fieldKey" class="field mfield" maxlength="50" :placeholder="slugify(editing.d.label)" />
    <p class="mhint m">Messages show the answer with <code>{ticket.form.field.{{ editing.d.fieldKey.trim() || slugify(editing.d.label) }}}</code>.</p>

    <div class="freq">
      <span>
        <b>Required</b>
        <small class="m">Members can't send the pop-up without it.</small>
      </span>
      <button
        type="button"
        role="switch"
        class="switch"
        :aria-checked="editing.d.required"
        aria-label="Required"
        @click="editing.d.required = !editing.d.required"
      />
    </div>

    <p v-if="fieldError && editing.d.label.trim()" class="fwarn ferr"><Icon name="alert" />{{ fieldError }}</p>
  </Modal>

  <Modal
    v-if="creatingForm"
    title="Add form"
    sub="A pop-up with up to 5 questions."
    action="Create form"
    :busy="busy"
    :disabled="!creatingForm.name.trim()"
    @close="creatingForm = null"
    @submit="submitCreateForm"
  >
    <label class="flabel">Name</label>
    <input v-model="creatingForm.name" class="field mfield" placeholder="BugReport" maxlength="50" required />
    <label class="flabel">Title</label>
    <input v-model="creatingForm.title" class="field mfield" placeholder="Bug Report" maxlength="45" />
    <div class="freq">
      <span>
        <b>Filtering</b>
        <small class="m">AutoMod keyword rules check text answers first.</small>
      </span>
      <button
        type="button"
        role="switch"
        class="switch"
        :aria-checked="creatingForm.filteringEnabled"
        aria-label="Filtering"
        @click="creatingForm.filteringEnabled = !creatingForm.filteringEnabled"
      />
    </div>
  </Modal>

  <Modal
    v-if="deletingForm"
    :title="`Remove ${deletingForm.name}?`"
    sub="Removes the form and its fields. Options using it open tickets without a pop-up."
    action="Remove form"
    danger
    :busy="busy"
    @close="deletingForm = null"
    @submit="confirmDeleteForm"
  />
</template>

<style scoped>
.fcols { grid-template-columns: minmax(0, 1.6fr) 70px minmax(0, 1.4fr) 60px; }
.fname { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.fname b { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.fname code { font: 12px ui-monospace, SFMono-Regular, Menlo, monospace; }
.fused { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.fhead { margin-top: 18px; align-items: center; }

.flay { display: grid; grid-template-columns: minmax(0, 1fr) 340px; gap: 28px; align-items: start; }
.fprev { position: sticky; top: 16px; }
@media (max-width: 1000px) { .flay { grid-template-columns: minmax(0, 1fr); } .fprev { position: static; } }

.ffield { display: grid; grid-template-columns: 26px minmax(0, 1fr) auto; gap: 12px; }
.fnum { width: 26px; height: 26px; display: grid; place-items: center; border-radius: 8px; background: var(--fill-hover); color: var(--muted); font-size: 12.5px; font-weight: 600; }
.fbtns { display: flex; align-items: center; gap: 6px; }
.fbtns .iconbtn { font-size: 15px; }
.fwarn { display: flex; align-items: center; gap: 6px; color: #f0b232; font-size: 12.5px; }
.fwarn .ic { width: 14px; height: 14px; flex-shrink: 0; }
.ferr { margin: 16px 0 0; font-size: 13.5px; }

/* Discord's pop-up, drawn in Discord's own colours so it reads as "what members see" */
.dm { padding: 18px 16px 14px; border-radius: 12px; background: #313338; color: #dbdee1; box-shadow: 0 8px 24px rgb(0 0 0 / .4); }
.dmhead { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; margin-bottom: 14px; }
.dmhead b { font-size: 18px; font-weight: 700; color: #f2f3f5; overflow-wrap: anywhere; }
.dmhead span { color: #b5bac1; font-size: 20px; line-height: 1; }
.dmnone { padding: 10px 0 14px; color: #b5bac1; font-size: 13.5px; }
.dmfield { margin-bottom: 16px; }
.dmlabel { font-size: 14px; font-weight: 600; color: #f2f3f5; overflow-wrap: anywhere; }
.dmlabel i { margin-left: 3px; color: #f23f43; font-style: normal; }
.dmdesc { margin-top: 2px; color: #b5bac1; font-size: 12.5px; overflow-wrap: anywhere; }
.dmin { margin-top: 8px; min-height: 40px; padding: 10px 12px; border-radius: 8px; background: #1e1f22; border: 1px solid #3f4147; color: #87898c; font-size: 14px; overflow-wrap: anywhere; }
.dmin.tall { min-height: 84px; }
.dmsel { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.dmsel .ic { width: 16px; height: 16px; rotate: 90deg; color: #b5bac1; flex-shrink: 0; }
.dmcheck { margin-top: 8px; }
.dmcheck span { display: block; width: 22px; height: 22px; border-radius: 6px; border: 1.5px solid #4e5058; }
.dmfoot { display: flex; justify-content: flex-end; align-items: center; gap: 18px; margin: 4px -16px -14px; padding: 14px 16px; border-radius: 0 0 12px 12px; background: #2b2d31; font-size: 14px; font-weight: 500; }
.dmsubmit { padding: 8px 18px; border-radius: 8px; background: #5865f2; color: #fff; }

.ftypes { display: flex; flex-wrap: wrap; gap: 8px; }
.ftype { height: 34px; padding: 0 14px; border: 0; border-radius: 999px; background: var(--fill); box-shadow: var(--ring-raised); color: var(--ink2); font-size: 13px; font-weight: 500; cursor: pointer; }
.ftype:hover { color: var(--ink); background: var(--fill-hover); }
.ftype[aria-checked="true"] { background: var(--ink); color: var(--page); box-shadow: none; }
.fpair { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.fopthead { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.fopt { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.3fr) 30px; gap: 8px; align-items: center; margin-bottom: 8px; }
.freq { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-top: 22px; padding: 14px 16px; border-radius: 16px; background: var(--fill); box-shadow: var(--ring-raised); }
.freq > span { display: flex; flex-direction: column; gap: 3px; }
.freq b { font-weight: 600; font-size: 14px; }
.freq small { font-size: 13px; }
.mhint code { font: 12px ui-monospace, SFMono-Regular, Menlo, monospace; }
@media (max-width: 700px) { .fcols { grid-template-columns: minmax(0, 1fr) auto auto; } .ffield > :nth-child(3) { display: flex; } }
@media (max-width: 600px) { .fopt { grid-template-columns: minmax(0, 1fr) 30px; } .fopt .field:nth-child(2) { grid-column: 1; } }
</style>
