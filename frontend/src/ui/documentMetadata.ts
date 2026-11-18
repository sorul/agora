// Form fields of the document metadata and the PATCH they produce.

import type {
  DocumentMetadata,
  DocumentMetadataPatch,
  DocumentOut,
  MetadataField,
} from '../api/types.ts'

interface MetadataInput {
  name: MetadataField
  type: 'date' | 'text'
  // Server limits of the labels.
  max?: number
}

// Shared by the upload and the edit forms.
export const METADATA_FIELDS: MetadataInput[] = [
  { name: 'publication_date', type: 'date' },
  { name: 'effective_date', type: 'date' },
  { name: 'document_version', type: 'text', max: 60 },
  { name: 'source_title', type: 'text', max: 200 },
]

// Form values of a document: unknown values stay empty.
export function storedMetadata(
  document: DocumentOut,
): Record<MetadataField, string> {
  return {
    publication_date: document.publication_date ?? '',
    effective_date: document.effective_date ?? '',
    document_version: document.document_version ?? '',
    source_title: document.source_title ?? '',
  }
}

// Only changed fields are sent; an emptied field is cleared (`null`).
export function metadataPatch(
  document: DocumentOut,
  values: Record<MetadataField, string>,
): DocumentMetadataPatch {
  const stored = storedMetadata(document)
  const patch: Partial<Record<MetadataField, string | null>> = {}
  for (const { name } of METADATA_FIELDS) {
    const value = values[name].trim()
    if (value !== stored[name]) {
      patch[name] = value === '' ? null : value
    }
  }
  return patch satisfies Partial<DocumentMetadata>
}
