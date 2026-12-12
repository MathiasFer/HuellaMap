import { useState, type FormEvent } from 'react'
import { reportTypeLabel, speciesLabel } from '../../api'
import { sexLabel } from '../../format'
import {
  EMPTY_CRITERIA,
  MAX_COLORS,
  parseColorInput,
  REPORT_TYPES,
  SEXES,
  SPECIES,
  type SearchCriteria,
} from '../../search/searchCriteria'

type Draft = Pick<SearchCriteria,
  'q' | 'types' | 'species' | 'sexes' | 'breed' | 'locality' | 'animalSize' | 'ageRange'> & { colors: string }

function toDraft(criteria: SearchCriteria): Draft {
  return {
    q: criteria.q,
    types: criteria.types,
    species: criteria.species,
    sexes: criteria.sexes,
    breed: criteria.breed,
    colors: criteria.colors.join(', '),
    locality: criteria.locality,
    animalSize: criteria.animalSize,
    ageRange: criteria.ageRange,
  }
}

function toggle<T>(values: T[], value: T): T[] {
  return values.includes(value) ? values.filter((item) => item !== value) : [...values, value]
}

function CheckboxGroup<T extends string>({
  legend,
  name,
  options,
  selected,
  label,
  onChange,
}: {
  legend: string
  name: string
  options: readonly T[]
  selected: T[]
  label: (value: T) => string
  onChange: (values: T[]) => void
}) {
  return (
    <fieldset className="search-choice-group">
      <legend>{legend}</legend>
      <div className="search-choices">
        {options.map((option) => (
          <label key={option} className="search-choice">
            <input
              type="checkbox"
              name={name}
              value={option}
              checked={selected.includes(option)}
              onChange={() => onChange(toggle(selected, option))}
            />
            {label(option)}
          </label>
        ))}
      </div>
    </fieldset>
  )
}

/**
 * Text and attribute filters. The page remounts this form whenever the URL criteria change, so the
 * draft always starts from the applied search. Changes are kept in a draft until the user submits, so typing does
 * not trigger a request per keystroke. Location, radius and sort are applied by the page directly.
 */
export default function SearchFilters({
  criteria,
  onApply,
}: {
  criteria: SearchCriteria
  onApply: (criteria: SearchCriteria) => void
}) {
  const [draft, setDraft] = useState<Draft>(() => toDraft(criteria))
  const [colorError, setColorError] = useState('')

  const update = <K extends keyof Draft>(key: K, value: Draft[K]) => setDraft((current) => ({ ...current, [key]: value }))

  const submit = (event: FormEvent) => {
    event.preventDefault()
    const requestedColors = draft.colors.split(',').map((color) => color.trim()).filter(Boolean)
    if (requestedColors.length > MAX_COLORS) {
      setColorError(`Ingresa como máximo ${MAX_COLORS} colores.`)
      return
    }
    setColorError('')
    onApply({
      ...criteria,
      q: draft.q.trim(),
      types: draft.types,
      species: draft.species,
      sexes: draft.sexes,
      breed: draft.breed.trim(),
      colors: parseColorInput(draft.colors),
      locality: draft.locality.trim(),
      animalSize: draft.animalSize.trim(),
      ageRange: draft.ageRange.trim(),
      page: 0,
    })
  }

  const clear = () => {
    setColorError('')
    onApply({ ...EMPTY_CRITERIA, sort: null })
  }

  return (
    <form className="search-filters" role="search" aria-label="Buscar reportes" onSubmit={submit}>
      <div className="search-query-row">
        <label className="field search-query-field">
          Buscar
          <input
            type="search"
            name="q"
            maxLength={100}
            value={draft.q}
            placeholder="Raza, color, barrio, descripción…"
            onChange={(event) => update('q', event.target.value)}
          />
        </label>
        <button className="button button-primary search-submit" type="submit">Buscar</button>
      </div>

      <details className="search-advanced" open={Boolean(
        criteria.types.length || criteria.species.length || criteria.sexes.length || criteria.breed
        || criteria.colors.length || criteria.locality || criteria.animalSize || criteria.ageRange,
      )}>
        <summary>Filtros</summary>
        <div className="search-advanced-body">
          <CheckboxGroup legend="Tipo de reporte" name="type" options={REPORT_TYPES} selected={draft.types} label={reportTypeLabel} onChange={(values) => update('types', values)} />
          <CheckboxGroup legend="Especie" name="species" options={SPECIES} selected={draft.species} label={speciesLabel} onChange={(values) => update('species', values)} />
          <CheckboxGroup legend="Sexo" name="sex" options={SEXES} selected={draft.sexes} label={sexLabel} onChange={(values) => update('sexes', values)} />
          <div className="form-grid">
            <label className="field">
              Raza
              <input name="breed" maxLength={100} value={draft.breed} onChange={(event) => update('breed', event.target.value)} />
            </label>
            <div className="field">
              <label htmlFor="search-colors">Colores</label>
              <input
                id="search-colors"
                name="color"
                maxLength={170}
                value={draft.colors}
                aria-describedby="search-color-help"
                aria-invalid={colorError ? true : undefined}
                onChange={(event) => update('colors', event.target.value)}
              />
              <span id="search-color-help" className="helper-text">Separa con comas; se buscan reportes con todos los colores.</span>
            </div>
            <label className="field">
              Localidad
              <input name="locality" maxLength={100} value={draft.locality} onChange={(event) => update('locality', event.target.value)} />
            </label>
            <label className="field">
              Tamaño
              <input name="animalSize" maxLength={100} value={draft.animalSize} onChange={(event) => update('animalSize', event.target.value)} />
            </label>
            <label className="field">
              Edad aproximada
              <input name="ageRange" maxLength={100} value={draft.ageRange} onChange={(event) => update('ageRange', event.target.value)} />
            </label>
          </div>
          <p className="helper-text">Raza, localidad, tamaño y edad buscan coincidencias exactas, sin distinguir mayúsculas ni tildes.</p>
          {colorError && <p className="message message-error" role="alert">{colorError}</p>}
          <div className="form-actions">
            <button className="button button-light" type="button" onClick={clear}>Limpiar filtros</button>
            <button className="button button-primary" type="submit">Aplicar filtros</button>
          </div>
        </div>
      </details>
    </form>
  )
}
