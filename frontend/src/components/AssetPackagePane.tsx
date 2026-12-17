import { useState } from 'react'
import { App, Alert, Upload } from 'antd'
import {
  CopyOutlined, FolderOpenOutlined, HistoryOutlined, InboxOutlined,
} from '@ant-design/icons'
import { useAssetMutations, useLatestUndoBatch, usePlanMutations } from '../api/planHooks'
import { usePickFolder } from '../api/hooks'
import type {
  AssetImportResult, AssetPreview, PlatformDraft, Product, ProductPlans,
} from '../api/types'

interface Props {
  product: Product
  plans: ProductPlans
  draft: PlatformDraft | null   // null = 基础素材
}

/** 素材包导出 / 批量传回 / 清空上传（V2.1 §7：F4/F5/F6）。
 *
 * 日常主流程：导出素材包 → 在电脑上改图（只改内容别改文件名）→ 整批传回自动归位。
 * 归位规则按类型区分：主图/详情图自由增减，规格图按规格值必须齐（缺了只警告不阻断）。
 */
export default function AssetPackagePane({ product, plans, draft }: Props) {
  const { message, modal } = App.useApp()
  const planMut = usePlanMutations(product.id)
  const asset = useAssetMutations(product.id)
  const pickFolder = usePickFolder()
  const { data: undoable } = useLatestUndoBatch()

  const [folder, setFolder] = useState('')
  const [exportFolder, setExportFolder] = useState('')
  const [batchRoot, setBatchRoot] = useState('')
  const [preview, setPreview] = useState<AssetPreview | null>(null)
  const [lastResult, setLastResult] = useState<AssetImportResult | null>(null)
  const target: 'base' | 'draft' = draft ? 'draft' : 'base'
  const targetLabel = draft ? `${draft.platform_label} 方案` : '基础素材'

  const choose = async (setter: (v: string) => void) => {
    try {
      const r = await pickFolder.mutateAsync()
      if (r.path) setter(r.path)
    } catch (e) {
      message.error((e as Error).message)
    }
  }

  const doExport = async () => {
    if (!exportFolder.trim()) { message.warning('先选导出目录'); return }
    try {
      const r = await asset.copyOut.mutateAsync({
        folder: exportFolder, draftId: draft?.id, includeVideo: true })
      message.success(`已复制 ${r.copied} 个文件到 ${r.dest}`)
    } catch (e) {
      message.error((e as Error).message)
    }
  }

  const doPreview = async () => {
    if (!folder.trim()) { message.warning('先选素材包目录'); return }
    try {
      const r = await asset.preview.mutateAsync({ folder, target, draftId: draft?.id })
      if (!r.ok) message.warning('这个目录里没有识别到 main- / detail- / spec- / video- 开头的图')
      setPreview(r)
    } catch (e) {
      message.error((e as Error).message)
    }
  }

  const confirmImport = () => {
    if (!preview) return
    const warn = preview.missing_spec_values.length > 0
      ? `\n\n注意：规格图缺 ${preview.missing_spec_values.length} 个规格（${preview.missing_spec_values.slice(0, 6).join('、')}${preview.missing_spec_values.length > 6 ? '…' : ''}）——其他图会照常传回。`
      : ''
    modal.confirm({
      title: `传回到「${targetLabel}」？`,
      width: 560,
      content: (
        <div style={{ fontSize: 12.5, lineHeight: 1.8 }}>
          将影响：主图 <b>{preview.main}</b> 张 / 详情图 <b>{preview.detail}</b> 张 /
          规格图 <b>{preview.spec}</b> 张 / 视频 <b>{preview.video}</b> 个
          <div style={{ color: 'var(--label-3)', marginTop: 6, whiteSpace: 'pre-wrap' }}>
            传回前会自动备份原有图片清单，原图移入回收站（不物理删除），事后可一键撤销。{warn}
          </div>
        </div>
      ),
      okText: '确认传回', cancelText: '再想想',
      onOk: async () => {
        const r = await asset.doImport.mutateAsync({ folder, target, draftId: draft?.id })
        setLastResult(r)
        setPreview(null)
        message.success(`传回完成：主图 ${r.imported.main} / 详情图 ${r.imported.detail} / 规格图 ${r.imported.spec} / 视频 ${r.imported.video}`)
        if (r.missing_spec_values.length) {
          message.warning(`规格图缺 ${r.missing_spec_values.length} 个规格：${r.missing_spec_values.slice(0, 6).join('、')}`)
        }
      },
    })
  }

  return (
    <div className="scroller">
      <div style={{ maxWidth: 1080, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 16 }}>
        {/* ── 当前编辑目标 ── */}
        <div className="card">
          <div className="card-bd" style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
            <span className="pill blue">当前目标：{targetLabel}</span>
            <span style={{ fontSize: 12, color: 'var(--label-3)' }}>
              {draft
                ? '导出/传回都只作用在这个平台方案上，基础素材与其他平台不受影响'
                : '导出/传回作用在基础素材（三个平台方案的共享来源）'}
            </span>
          </div>
        </div>

        {/* ── 导出 ── */}
        <div className="card">
          <div className="card-hd">
            <div>
              <h3>1. 导出素材</h3>
              <div className="sub">
                选一个本地目录，系统把素材直接复制过去（文件本来就在本机，不走浏览器下载）；
                改完图再从下面「批量传回」归位
              </div>
            </div>
          </div>
          <div className="card-bd">
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginBottom: 12 }}>
              <input
                className="field mono"
                style={{ flex: '1 1 380px', minWidth: 260 }}
                placeholder="导出到哪？例如 C:\Users\你\Desktop\A0022-素材"
                value={exportFolder}
                onChange={(e) => setExportFolder(e.target.value)}
              />
              <button type="button" className="btn" onClick={() => choose(setExportFolder)}>
                <FolderOpenOutlined /> 选择目录
              </button>
              <button type="button" className="btn primary" onClick={doExport}
                disabled={asset.copyOut.isPending}>
                <CopyOutlined /> 复制素材到该目录
              </button>
            </div>
            <pre style={{
              margin: 0, fontSize: 11.5, lineHeight: 1.7, color: 'var(--label-2)',
              background: 'var(--bg-card-sunk)', padding: '10px 12px', borderRadius: 9,
              overflow: 'auto',
            }}>{`${product.product_code}-${targetLabel}/
├─ 01-主图/    main-01.jpg  main-02.jpg …    数量自由增减
├─ 02-详情图/  detail-01.jpg …               数量自由增减
├─ 03-规格图/  spec-规格值.jpg …             只含方案现存规格（删过的不出）
└─ 04-视频/    video-01.mp4                  0~1 个`}</pre>
            <Alert
              type="info"
              showIcon
              style={{ marginTop: 10 }}
              message="改图建议：只改图片内容，别改文件名（除非删除）；要调顺序就改文件名前面的数字。"
              description="规格图尤其要保留 spec-规格值 这个命名，否则传回无法自动归位。规格值里的 / \\ : * ? 等非法字符导出时会变成下划线，传回按同一套规则匹配；方案里删掉的规格，目录里遗留的对应文件传回时会被自动忽略。"
            />
          </div>
        </div>

        {/* ── 批量传回 ── */}
        <div className="card">
          <div className="card-hd">
            <div>
              <h3>2. 批量传回（按文件名自动归位）</h3>
              <div className="sub">
                选改好的素材包目录 → 先预览影响范围 → 确认后归位；规格图缺了会警告但不阻断
              </div>
            </div>
          </div>
          <div className="card-bd">
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
              <input
                className="field mono"
                style={{ flex: '1 1 380px', minWidth: 260 }}
                placeholder="素材包目录，例如 C:\Users\你\Desktop\A0018-宠物毛绒玩具"
                value={folder}
                onChange={(e) => { setFolder(e.target.value); setPreview(null) }}
              />
              <button type="button" className="btn" onClick={() => choose(setFolder)}>
                <FolderOpenOutlined /> 选择目录
              </button>
              <button type="button" className="btn tinted" onClick={doPreview}
                disabled={asset.preview.isPending}>
                预览影响
              </button>
              <button type="button" className="btn primary" onClick={confirmImport} disabled={!preview}>
                确认传回
              </button>
            </div>

            {preview && (
              <div style={{ marginTop: 12 }}>
                <div className="sect-t">预览结果</div>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                  <span className="pill gray no-dot">主图 {preview.main}</span>
                  <span className="pill gray no-dot">详情图 {preview.detail}</span>
                  <span className={`pill ${preview.missing_spec_values.length ? 'orange' : 'green'} no-dot`}>
                    规格图 {preview.spec}
                  </span>
                  <span className="pill gray no-dot">视频 {preview.video}</span>
                </div>
                {preview.missing_spec_values.length > 0 && (
                  <div className="issue-list" style={{ marginTop: 8 }}>
                    <div className="issue-row note">
                      <span className="lv" />
                      <span className="lb">规格图缺失 {preview.missing_spec_values.length} 个</span>
                      <span className="dt">{preview.missing_spec_values.join('、')}</span>
                    </div>
                  </div>
                )}
              </div>
            )}

            {lastResult && (
              <div style={{ marginTop: 14 }}>
                <div className="sect-t">上次传回结果</div>
                <div style={{ fontSize: 12, color: 'var(--label-2)' }}>
                  主图 {lastResult.imported.main} / 详情图 {lastResult.imported.detail} /
                  规格图 {lastResult.imported.spec} / 视频 {lastResult.imported.video}
                  {lastResult.trashed > 0 && `；原图 ${lastResult.trashed} 张已移入回收站`}
                </div>
                <button
                  type="button"
                  className="btn sm"
                  style={{ marginTop: 8 }}
                  onClick={() => asset.undo.mutate(lastResult.batch_id, {
                    onSuccess: () => { message.success('已撤销本次传回'); setLastResult(null) },
                    onError: (e) => message.error(e.message),
                  })}
                >
                  <HistoryOutlined /> 撤销本次传回
                </button>
              </div>
            )}

            {undoable?.batch_id && !lastResult && (
              <div style={{ marginTop: 12, fontSize: 12, color: 'var(--label-3)' }}>
                最近一次传回（{undoable.product_code}
                {undoable.created_at ? ` · ${new Date(undoable.created_at).toLocaleString('zh-CN')}` : ''}）还可以撤销：
                <button
                  type="button"
                  className="btn sm"
                  style={{ marginLeft: 8 }}
                  onClick={() => asset.undo.mutate(undoable.batch_id!, {
                    onSuccess: () => message.success('已撤销'),
                    onError: (e) => message.error(e.message),
                  })}
                >
                  撤销
                </button>
                <span style={{ marginLeft: 6, color: 'var(--label-4)' }}>（只保留最近一次）</span>
              </div>
            )}
          </div>
        </div>

        {/* ── 多个商品一次传回 ── */}
        <div className="card">
          <div className="card-hd">
            <div>
              <h3>3. 多个商品一起传回</h3>
              <div className="sub">
                选一个总目录，程序扫描里面的子目录、按货号匹配商品，一次性全部归位
              </div>
            </div>
          </div>
          <div className="card-bd">
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
              <input
                className="field mono"
                style={{ flex: '1 1 380px', minWidth: 260 }}
                placeholder="总目录，例如 C:\Users\你\Desktop\我的素材包"
                value={batchRoot}
                onChange={(e) => setBatchRoot(e.target.value)}
              />
              <button type="button" className="btn" onClick={() => choose(setBatchRoot)}>
                <FolderOpenOutlined /> 选择总目录
              </button>
              <button
                type="button"
                className="btn primary"
                disabled={asset.importBatch.isPending}
                onClick={() => {
                  if (!batchRoot.trim()) { message.warning('先选总目录'); return }
                  asset.importBatch.mutateAsync({ root: batchRoot, target, draftId: draft?.id })
                    .then((r) => {
                      message.success(`已处理 ${r.matched_products} 个商品（共扫描 ${r.results.length} 个子目录）`)
                      const bad = r.results.filter((x) => !x.matched || x.error)
                      if (bad.length) {
                        modal.info({
                          title: '有子目录没有归位',
                          width: 520,
                          content: (
                            <div style={{ fontSize: 12.5 }}>
                              {bad.map((x, i) => (
                                <div key={i}>
                                  {String(x.folder)}：
                                  {x.error ? String(x.error) : String((x as { message?: string }).message ?? '未匹配到商品')}
                                </div>
                              ))}
                            </div>
                          ),
                        })
                      }
                    })
                    .catch((e: Error) => message.error(e.message))
                }}
              >
                开始批量传回
              </button>
            </div>
            <div className="hint" style={{ marginTop: 8 }}>
              子目录名要以货号开头（如 <span className="tag mono">A0001-宠物毛绒玩具</span>），
              程序按第一个「-」前面的货号匹配商品。
            </div>
          </div>
        </div>

        {/* ── 批量上传 / 全部清空 ── */}
        <div className="card">
          <div className="card-hd">
            <div>
              <h3>4. 批量上传 与 全部清空</h3>
              <div className="sub">
                上传按类型归类；清空会先把原图移入回收站并留下可撤销的备份
              </div>
            </div>
          </div>
          <div className="card-bd">
            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
              {(['main', 'detail', 'spec', 'video'] as const).map((t) => (
                <Upload
                  key={t}
                  multiple
                  showUploadList={false}
                  accept={t === 'video' ? 'video/*' : 'image/*'}
                  customRequest={({ file, onSuccess }) => {
                    planMut.uploadImages.mutate({
                      productId: product.id, imageType: t, target,
                      draftId: draft?.id, files: [file as File],
                    }, {
                      onSuccess: (n) => message.success(`已上传 ${n} 条到「${t === 'main' ? '主图' : t === 'detail' ? '详情图' : t === 'spec' ? '规格图' : '视频'}」`),
                      onError: (e) => message.error(e.message),
                    })
                    onSuccess?.({})
                  }}
                >
                  <button type="button" className="btn">
                    <InboxOutlined /> 上传{t === 'main' ? '主图' : t === 'detail' ? '详情图' : t === 'spec' ? '规格图' : '视频'}
                  </button>
                </Upload>
              ))}
            </div>
            <div className="hint" style={{ marginTop: 8 }}>
              规格图上传需要选择对应规格值（在上方「规格图对照」表里逐个补最省事）。
            </div>

            <div className="divider" style={{ margin: '14px 0' }} />

            <div className="rowflex" style={{ gap: 8, flexWrap: 'wrap' }}>
              <span style={{ fontSize: 12, color: 'var(--label-2)' }}>全部清空：</span>
              {(['main', 'detail', 'spec', 'video'] as const).map((t) => (
                <button
                  key={t}
                  type="button"
                  className="btn sm danger-ghost"
                  onClick={() => modal.confirm({
                    title: `清空「${targetLabel}」的${t === 'main' ? '主图' : t === 'detail' ? '详情图' : t === 'spec' ? '规格图' : '视频'}？`,
                    content: '原图不会物理删除，会移入回收站；清空前会自动记录，可一键撤销。',
                    okText: '清空', okButtonProps: { danger: true }, cancelText: '取消',
                    onOk: () => planMut.clearAssets.mutateAsync(
                      { target, draftId: draft?.id, imageTypes: [t] })
                      .then((r) => message.success(`已清空（${r.trashed} 张原图移入回收站，可撤销）`))
                      .catch((e: Error) => message.error(e.message)),
                  })}
                >
                  清空{t === 'main' ? '主图' : t === 'detail' ? '详情图' : t === 'spec' ? '规格图' : '视频'}
                </button>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
