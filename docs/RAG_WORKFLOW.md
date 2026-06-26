# RAG Workflow

## Recommended Flow

1. Convert the PDF to Markdown.
2. Review the generated Markdown manually.
3. Remove obvious hallucinations or duplicate sections.
4. Split large Markdown files if your knowledge base has chunk-size limits.
5. Import into Dify or another RAG system.
6. Test retrieval with model names, parameter names, and real selection questions.

## Chunking Advice

For product catalogs, chunk boundaries should not cut through a product section. A good chunk should contain:

- product title,
- model,
- category,
- key parameters,
- notes or applicability constraints.

## Quality Checks

Ask questions such as:

- Which model supports 100 MHz bandwidth?
- Compare Model A and Model B.
- Which product has 0-30 V output?
- What are the differences between these variants?

If retrieval misses obvious products, check whether headings contain concrete model names.
