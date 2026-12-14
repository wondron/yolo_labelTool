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

  it('把相对仓库的写法和完整路径认成同一个文件', () => {
    expect(samePath('runs/train/weights/best.onnx', 'D:\\code\\repo\\runs\\train\\weights\\best.onnx')).toBe(true)
    expect(samePath('D:\\code\\repo\\backend\\config\\model\\yolo26.onnx', 'backend/config/model/yolo26.onnx')).toBe(true)
    expect(samePath('/home/me/repo/runs/train/weights/best.onnx', 'runs\\train\\weights\\best.onnx')).toBe(true)
    // 要断在目录的边界上
    expect(samePath('weights/best.onnx', 'D:\\code\\repo\\runs\\train\\myweights\\best.onnx')).toBe(false)
    expect(samePath('runs/train/weights/best.onnx', 'backend/config/model/yolo26.onnx')).toBe(false)
    // 两个都是完整路径：不按结尾比
    expect(samePath('D:\\a\\best.onnx', 'E:\\b\\a\\best.onnx')).toBe(false)
    expect(samePath('', 'D:\\models\\best.onnx')).toBe(false)
  })
})
