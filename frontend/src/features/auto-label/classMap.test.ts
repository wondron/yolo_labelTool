import { describe, expect, it } from 'vitest'
import { defaultClassMap, namesFor, withName } from './classMap'

const classes = [{ id: 0, name: '锅' }, { id: 1, name: 'Person' }, { id: 2, name: 'cup' }]
const model = ['person', 'cup', 'bottle']

describe('which of the model classes to look for', () => {
  it('starts with the classes of the same name, whatever the case', () => {
    expect([...defaultClassMap(model, classes, new Map())]).toEqual([['person', 1], ['cup', 2]])
  })

  it('what was chosen last time wins, as far as it still exists', () => {
    const remembered = new Map([['bottle', 2], ['person', 0], ['dog', 1], ['cup', 9]])
    const map = defaultClassMap(model, classes, remembered)
    // cup was chosen for a class that is gone, and class 2 (cup) already gets the bottles
    expect([...map]).toEqual([['bottle', 2], ['person', 0]])
  })

  it('several model classes can become one, each model class only one', () => {
    const map = withName(withName(new Map(), 'cup', 2), 'bottle', 2)
    expect(namesFor(map, model, 2)).toEqual(['cup', 'bottle'])
    expect(namesFor(withName(map, 'cup', 0), model, 2)).toEqual(['bottle'])
    expect([...withName(map, 'cup', null)]).toEqual([['bottle', 2]])
    expect(map.size).toBe(2) // unchanged
  })
})
