import { useState } from 'react'
import { App, Upload } from 'antd'
import {
  ArrowLeftOutlined, ArrowRightOutlined, CopyOutlined, DeleteOutlined, SyncOutlined,
} from '@ant-design/icons'
import { usePlanMutations } from '../api/planHooks'
import type { DraftImage, PlatformDraft } from '../api/types'
import { ASSET_TYPE_LABELS } from '../api/types'

const ORDER: Array<'main' | 'detail' | 'spec' | 'video'> =
  ['main', 'detail', 'spec', 'video']

interface Props {
  productId: number
  draft: PlatformDraft
}

/** 平台方案图片组（V2.1 §5/F3）：记录独立、文件共享。
 *
 * 新方案从基础素材复制时只复制「记录」（指向同一图片文件，不占额外磁盘）；
 * 只有在方案里替换/新上传的图才落到 data/products/{库}/{货号}/platform/{平台}/；
 * 删图只删记录，不影响基础素材和其他平台。
 */
export default function PlanImagePane({ productId, draft }: Props) {
  const { message, modal } = App.useApp()
  const mut = usePlanMutations(productId)

  const byType = (t: string) => draft.images.filter((i) => i.image_type === t)
  const missingSpec = draft.skus.filter((s) => s.is_listed && !s.spec_image_url)

  const move = (img: DraftImage, dir: -1 | 1) => {
    const rows = byType(img.image_type)
    const idx = rows.findIndex((r) => r.id === img.id)
    const target = idx + dir
    if (target < 0 || target >= rows.length) return
    const ids = rows.map((r) => r.id)
    ;[ids[idx], ids[target]] = [ids[target], ids[idx]]
    mut.reorderImages.mutate(
      { draftId: draft.id, imageType: img.image_type, orderedIds: ids },
      { onError: (e) => message.error(e.message) })
  }

  const removeImage = (img: DraftImage) => {
    mut.removeImage.mutate({ draftId: draft.id, imageRowId: img.id }, {
      onSuccess: () => message.success('已从本方案移出（基础素材与其他平台不受影响）'),
      onError: (e) => message.error(e.message),
    })
  }

  const upload = (imageType: string, files: File[], specValue?: string) => {
    mut.uploadImages.mutate({
      productId, imageType, target: 'draft', draftId: draft.id, specValue, files,
    }, {
      onSuccess: (n) => message.success(`已上传 ${n} 张到「${draft.platform_label}」（只影响本平台）`),
      onError: (e) => message.error(e.message),
    })
  }

  return (
    <div className="scroller">
      <div style={{ maxWidth: 1180, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 16 }}>
        <div className="card">
          <div className="card-hd">
            <div>
              <h3>{draft.platform_label} · 图片组</h3>
              <div className="sub">
                这套图只属于「{draft.platform_label}」——增删改都只影响本方案；
                标「借用基础素材」的是共享文件，不占额外磁盘
              </div>
            </div>
            <div className="sp">
              <button
                type="button"
                className="btn sm"
                onClick={() => modal.confirm({
                  title: '从基础素材补齐图片？',
                  content: '会把基础素材里本方案还没有的图补进来（只复制记录，共享文件，不占额外磁盘）。',
                  okText: '补齐', cancelText: '取消',
                  onOk: async () => {
                    let total = 0
                    for (const kind of ['main', 'detail', 'spec', 'video']) {
                      const r = await mut.copyFromBase.mutateAsync(
                        { draftId: draft.id, imageType: kind })
                      total += r.added
                    }
                    if (total > 0) message.success(`已从基础素材补齐 ${total} 张`)
                    else message.info('基础素材里没有更多可补的图了')
                  },
                })}
              >
                <CopyOutlined /> 从基础素材补齐
              </button>
            </div>
          </div>
        </div>

        {ORDER.map((t) => {
          const rows = byType(t)
          const isSpec = t === 'spec'
          return (
            <div className="card" key={t}>
              <div className="card-hd">
                <div>
                  <h3>{ASSET_TYPE_LABELS[t]}<span className="cnt" style={{ marginLeft: 6 }}>{rows.length}</span></h3>
                  {isSpec && (
                    <div className="sub">
                      规格图按规格值对应，本平台上架的每个规格都该有一张
                      {missingSpec.length > 0 && (
                        <span style={{ color: 'var(--red-ink)', marginLeft: 6 }}>
                          当前缺 {missingSpec.length} 个规格的图
                        </span>
                      )}
                    </div>
                  )}
                </div>
                <div className="sp">
                  <Upload
                    multiple
                    showUploadList={false}
                    accept={t === 'video' ? 'video/*' : 'image/*'}
                    customRequest={({ file, onSuccess }) => {
                      upload(t, [file as File])
                      onSuccess?.({})
                    }}
                  >
                    <button type="button" className="btn sm">
                      {isSpec ? '上传规格图（下方按规格对应）' : `上传${ASSET_TYPE_LABELS[t]}`}
                    </button>
                  </Upload>
                </div>
              </div>
              <div className="card-bd flush">
                {rows.length === 0 ? (
                  <div className="empty"><b>本方案还没有{ASSET_TYPE_LABELS[t]}</b>
                    <div>可以上传，或点上方「从基础素材补齐」</div>
                  </div>
                ) : (
                  <div className="gal" style={{ padding: '12px 14px' }}>
                    {rows.map((img, idx) => (
                      <figure className="cell" key={img.id} style={{ width: 122 }}>
                        <div className="img-card">
                          {t === 'video'
                            ? <video src={img.url ?? undefined} style={{ width: '100%', height: 122, objectFit: 'cover' }} muted />
                            : <img src={img.url ?? undefined} alt="" style={{ width: '100%', height: 122, objectFit: 'cover' }} />}
                          <button
                            type="button"
                            className="img-card-del"
                            title="从本方案移出（不影响基础素材与其他平台）"
                            onClick={() => removeImage(img)}
                          >
                            <DeleteOutlined style={{ fontSize: 12 }} />
                          </button>
                          <Upload
                            showUploadList={false}
                            accept={t === 'video' ? 'video/*' : 'image/*'}
                            customRequest={({ file, onSuccess }) => {
                              upload(t, [file as File], img.spec_value ?? undefined)
                              onSuccess?.({})
                            }}
                          >
                            <button type="button" className="img-card-replace" title="替换这张（只改本平台）">
                              <SyncOutlined style={{ fontSize: 12 }} />
                            </button>
                          </Upload>
                          <span className="img-idx">
                            {idx + 1}
                            {isSpec && img.spec_value ? ` · ${img.spec_value}` : ''}
                          </span>
                        </div>
                        <div className="cap" style={{ display: 'flex', gap: 4, justifyContent: 'center' }}>
                          <button type="button" className="btn sm ghost" disabled={idx === 0}
                            onClick={() => move(img, -1)} title="前移">
                            <ArrowLeftOutlined />
                          </button>
                          <button type="button" className="btn sm ghost" disabled={idx === rows.length - 1}
                            onClick={() => move(img, 1)} title="后移">
                            <ArrowRightOutlined />
                          </button>
                        </div>
                        <div className="cap" style={{ color: img.own ? 'var(--accent)' : 'var(--label-4)' }}>
                          {img.own ? '本平台专属' : '借用基础素材'}
                        </div>
                      </figure>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )
        })}

        {/* 规格图 ↔ 规格 对应表：缺哪张一眼看到 */}
        <div className="card">
          <div className="card-hd">
            <div>
              <h3>规格图对照</h3>
              <div className="sub">本平台上架的规格各自用哪张图；缺图的可以直接在这里补</div>
            </div>
          </div>
          <div className="card-bd flush">
            <table className="tbl auto">
              <thead>
                <tr>
                  <th>SKU 编码</th><th>规格值</th><th className="c">本平台</th>
                  <th className="c">规格图</th><th className="r">补图</th>
                </tr>
              </thead>
              <tbody>
                {draft.skus.map((s) => (
                  <tr key={s.id} className={s.is_listed ? '' : 'sku-unlisted'}>
                    <td><span className="cell-in mono">{s.internal_sku_code}</span></td>
                    <td>
                      {s.localized_spec.map((i) => `${i.name}：${i.value}`).join(' / ') || '—'}
                    </td>
                    <td className="c">
                      <span className={`pill ${s.is_listed ? 'green' : 'gray'} no-dot`}>
                        {s.is_listed ? '上架' : '未上架'}
                      </span>
                    </td>
                    <td className="c">
                      {s.spec_image_url
                        ? <img src={s.spec_image_url} width={30} height={30}
                            style={{ borderRadius: 7, objectFit: 'cover' }} alt="" />
                        : (s.is_listed
                          ? <span className="tag" style={{ color: 'var(--red-ink)' }}>缺图</span>
                          : <span style={{ color: 'var(--label-4)' }}>—</span>)}
                    </td>
                    <td className="r">
                      <Upload
                        showUploadList={false}
                        accept="image/*"
                        customRequest={({ file, onSuccess }) => {
                          const value = s.localized_spec[0]?.value
                            ?? s.work_spec?.[0]?.value ?? ''
                          upload('spec', [file as File], value)
                          onSuccess?.({})
                        }}
                      >
                        <button type="button" className="btn sm">上传</button>
                      </Upload>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  )
}
