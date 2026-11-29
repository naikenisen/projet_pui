# AI-assisted pharmaceutical analysis software

Pipeline that analyses hospital prescriptions by combining a Knowledge-Based System (KBS), a retrieval module over
clinical guidelines (RAG), the dosage section of the ANSM summaries of product characteristics (RCP) and a large
language model (LLM).

**Online demo:** https://projetpui.streamlit.app/

Remote inference requires an OpenRouter API key, set in the environment or in a `.env` file at the project root:
```
OPENROUTER_API_KEY=your_key
```

The OpenRouter client is shared and created only when a remote request is needed. Importing the modules or
displaying CLI help does not require a key; a remote request without one raises an explicit error.
Use `--local` for Hugging Face inference without an OpenRouter key (see below).

## BACKEND

### Overall architecture

![Figure 1](paper/figures_en/figure_1.png)

| Script | Role |
|---|---|
| `indexing.py` | Indexes the guidelines (PDF) in a vector database (ChromaDB) |
| `retrieval.py` | Searches the vector database for the passages useful for a patient |
| `kbs.py` | Knowledge-Based System (KBS): turns a patient into facts and runs the CLIPS rules on them |
| `create_rule.py` | Drafts a personalized CLIPS rule with the LLM from a pharmacist request, checks it and saves it |
| `rcp.py` | Finds the ANSM RCP of each ongoing drug (`ressources/rag/RCP/`) and reads its dosage section (4.2) |
| `generation.py` | Analyses a patient with the LLM along with KBS alerts, retrieved passages and RCP excerpts |
| `main.py` | Runs the KBS, the retrieval and the RCP search, then the generation |


### Run from a terminal

Patients are read from `full_dataset/`; results are saved in `inference_results.json`.

```bash
# FRun the full pipeline on the dataset
python3 main.py --remaining   # analyse patients without a result
python3 main.py --all         # analyse all patients (overwrites results)
python3 indexing.py           # index new docs from ressources/rag/RAG_Docs/ to the vectorial database

# Run inference on one individual patient
python3 retrieval.py  --folder full_dataset --patient-id <patient_id>   # retreive relevant passages
python3 kbs.py        --folder full_dataset --patient-id <patient_id>   # detected alerts
python3 rcp.py        --folder full_dataset --patient-id <patient_id>   # RCP found for each prescription line
python3 generation.py --folder full_dataset --patient-id <patient_id>   # decision + justification (no KBS/RAG/RCP)
```
To have the LLM draft a personalized rule (it is displayed, then saved after confirmation):

```bash
python3 create_rule.py --folder full_dataset --request "Alert if metformin with an eGFR < 30 mL/min"
```

### Local inference (Hugging Face)

Install the optional local dependencies in your Python environment.

Without `--local`, the existing OpenRouter behavior remain the default. 

```bash
python3 indexing.py --local 

python3 main.py --local --remaining 

python3 generation.py --local --folder full_dataset --patient-id <patient_id>
```

Models are downloaded from Hugging Face on first use and cached on disk. 

### Details of the pipeline

- 📄 [Figure 2 – RAG](paper/figures_en/figure_2.pdf)
- 📄 [Figure 3 – Knowledge-Based System (KBS)](paper/figures_en/figure_3.pdf)
- 📄 [Figure 4 – Generation (LLM)](paper/figures_en/figure_4.pdf)


## FRONTEND

Launch Streamlit with local inference option after the `--` separator:

```bash
streamlit run app.py -- --local
```

```
# The frontend code is organized in pages, one script for each pages of the app

app.py                         entry point
inference_results.json         analysis results saved by main.py
ui/
├── page_analysis_results.py   Page named “Résultats d'analyse”
├── page_patient_result.py     Page shown when you click on a patient
├── page_kbs_rules.py          Page named “Règles du KBS”
├── page_rag_documents.py      Page named “Documents du RAG”
├── common.py                  code shared by the pages
└── style.css                  style of the whole interface
```

## DATA AND OTHER FILES

```
archive/                         previous extraction (not versioned): dataset/, inference_results.json,
                                 label_results.json, preprocessing/ip.json and the old CSV and JSON files
full_dataset/                    patients of the latest extraction (not versioned), built by preprocessing/preprocessing.py:
                                 current prescription lines, latest lab values, sex and clinical values
ressources/
├── kbs/
│   ├── base.clp                 CLIPS fact model, unit conversions, dose calculations, generic interaction rule
│   ├── generic_rules.clp        drug interactions from the ANSM Thesaurus and DDI-Predictor (CLIPS facts)
│   ├── personalized_rules.clp   hospital-specific CLIPS rules, written by create_rule.py (e.g. apixaban dose)
│   ├── statistical_rules.clp    "at-risk patient" situations drawn from past pharmaceutical interventions
│   └── KBS_Docs/                source documents of the generic rules (ANSM Thesaurus, DDI-Predictor)
├── rag/
│   ├── RAG_Docs/                guidelines (PDF) used by the RAG
│   ├── chroma_db/               vector database created by indexing.py
│   └── RCP/                     ANSM RCP, one Markdown file per product (CIS code): front matter + section 4.2,
│                                read by rcp.py
└── lab_reference_ranges.json    lab reference ranges, used by retrieval.py and generation.py
preprocessing/                   python3 preprocessing/preprocessing.py: anonymises the raw CSV extractions
                                 (raw_extraction/ -> original_dataset/, random identifiers without seed, not versioned)
                                 then builds full_dataset/; the rows sharing a prescription number are merged
paper/                           article, presentation and figures (paper/figures_en/)
```




