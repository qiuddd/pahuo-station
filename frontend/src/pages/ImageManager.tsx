import { useState } from 'react'
import { App, Button, Image as AntImage, Popconfirm, Space, Upload } from 'antd'
import { DeleteOutlined, SwapOutlined, UploadOutlined } from '@ant-design/icons'
import { useImageMutations } from '../api/hooks'
import type { ImageInfo } from '../api/types'

interface Props {
  productId: number
  images: ImageInfo[]
}

/** 图片管理：新增/替换/删除/拖拽排序（PRD #20/#21） */
export default function ImageManager({ productId, images }: Props) {
  const { message } = App.useApp()
  const { add, replace, remove, reorder } = useImageMutations()
  const [dragId, setDragId] = useState<number | null>(null)
  const [overId, setOverId] = useState<number | null>(null)

  const render = (type: 'main' | 'detail') => {
    const list = images.filter((i) => i.image_type === type && i.url)
    const title = type === 'main' ? '主图' : '详情图'

    const commitOrder = (ids: number[]) => {
      reorder.mutate(
        { productId, imageType: type, orderedIds: ids },
        { onSuccess: () => message.success('已保存排序'), onError: (e) => message.error(e.message) },
      )
    }

    return (
      <div style={{ marginBottom: 20 }}>
        <h4>
          {title}（{list.length}）
          <Upload
            showUploadList={false}
            accept="image/*"
            multiple
            customRequest={({ file }) =>
              add.mutate(
                { productId, file: file as File, imageType: type },
                { onSuccess: () => message.success('图片已上传'), onError: (e) => message.error(e.message) },
              )
            }
          >
            <Button size="small" icon={<UploadOutlined />} style={{ marginLeft: 12 }}>
              上传{title}
            </Button>
          </Upload>
        </h4>
        {list.length === 0 ? (
          <div style={{ color: '#bbb', padding: '8px 0' }}>暂无图片</div>
        ) : (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
            {list.map((img) => (
              <div
                key={img.id}
                className={`img-card${overId === img.id ? ' drag-over' : ''}`}
                draggable
                onDragStart={() => setDragId(img.id)}
                onDragEnd={() => { setDragId(null); setOverId(null) }}
                onDragOver={(e) => { e.preventDefault(); setOverId(img.id) }}
                onDragLeave={() => setOverId((v) => (v === img.id ? null : v))}
                onDrop={(e) => {
                  e.preventDefault()
                  setOverId(null)
                  if (dragId === null || dragId === img.id) return
                  const ids = list.map((i) => i.id)
                  const from = ids.indexOf(dragId)
                  const to = ids.indexOf(img.id)
                  if (from < 0 || to < 0) return
                  ids.splice(to, 0, ...ids.splice(from, 1))
                  commitOrder(ids)
                }}
              >
                <span className="img-idx">{img.sort_order}</span>
                <AntImage
                  src={img.url!}
                  width={106}
                  height={106}
                  style={{ objectFit: 'cover' }}
                  preview={false}
                />
                <div className="img-actions">
                  <Upload
                    showUploadList={false}
                    accept="image/*"
                    customRequest={({ file }) =>
                      replace.mutate(
                        { imageId: img.id, file: file as File },
                        { onSuccess: () => message.success('已替换'), onError: (e) => message.error(e.message) },
                      )
                    }
                  >
                    <Button size="small" type="text" icon={<SwapOutlined style={{ color: '#fff' }} />} />
                  </Upload>
                  <Popconfirm
                    title="删除该图片？"
                    description="文件将移入回收目录"
                    onConfirm={() =>
                      remove.mutate(img.id, {
                        onSuccess: () => message.success('已删除'),
                        onError: (e) => message.error(e.message),
                      })
                    }
                  >
                    <Button size="small" type="text" icon={<DeleteOutlined style={{ color: '#fff' }} />} />
                  </Popconfirm>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    )
  }

  return (
    <div>
      {render('main')}
      {render('detail')}
      <Space style={{ color: '#888' }}>
        提示：拖动图片可调整顺序（松手后自动保存）；角标数字为当前顺序，第一张主图将作为商品封面。
      </Space>
    </div>
  )
}
