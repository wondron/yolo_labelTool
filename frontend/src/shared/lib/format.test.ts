import { describe, expect, it } from 'vitest'
import { fileName, formatRemaining, samePath } from './format'

describe('format', () => {
  it('says how long is left the way people round it', () => {
    expect(formatRemaining(20)).toBe('不到 1 分钟')
    expect(formatRemaining(12 * 60 + 10)).toBe('约 12 分钟')
    expect(formatRemaining(3600)).toBe('约 1 小时')
    expect(formatRemaining(3600 + 5 * 60)).toBe('约 1 小时 5 分钟')
  })

  it('reads Windows and POSIX paths', () => {
    expect(fileName('D:\\runs\\train\\weights\\best.onnx')).toBe('best.onnx')
    expect(fileName('/home/me/best.onnx')).toBe('best.onnx')
    expect(samePath('D:\\Runs\\best.onnx', 'd:/runs/best.onnx')).toBe(true)
    expect(samePath('D:\\runs\\best.onnx', 'D:\\runs\\last.onnx')).toBe(false)
  })
})
