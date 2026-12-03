import type { ClassMap } from '../../entities/auto-label'
import type { LabelClass } from '../../entities/label-class'

function sameName(a: string, b: string): boolean {
  return a.trim().toLocaleLowerCase() === b.trim().toLocaleLowerCase()
}

/** To start with: for every class what it was last time, else the model's class of the same name. */
export function defaultClassMap(modelClasses: readonly string[], classes: readonly LabelClass[], remembered: ClassMap): ClassMap {
  const map = new Map([...remembered].filter(([name, id]) => modelClasses.includes(name) && classes.some(entry => entry.id === id)))
  const served = new Set(map.values())
  for (const { id, name } of classes) {
    const same = served.has(id) ? undefined : modelClasses.find(entry => !map.has(entry) && sameName(entry, name))
    if (same !== undefined) map.set(same, id)
  }
  return map
}

/** The model's classes that become class `id`, in the model's order. */
export function namesFor(map: ClassMap, modelClasses: readonly string[], id: number): string[] {
  return modelClasses.filter(name => map.get(name) === id)
}

/** The same map with `name` becoming class `id`, or ignored when id is null. */
export function withName(map: ClassMap, name: string, id: number | null): ClassMap {
  const next = new Map(map)
  if (id === null) next.delete(name)
  else next.set(name, id)
  return next
}
