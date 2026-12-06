# Normalization design and dependency assumptions

The source dictionary has 61 attributes in eight relations. All layouts represent these same source facts. The [forward mapping](../sql/schema/forward_mapping.sql) builds each layout independently from staging. The [attribute map](../design/gate02/attribute_mapping.csv) identifies the source relation and attribute of every target column, including repeated slots, equal key aliases and residual rows.

## Declared business model

The normal-form claim concerns the **set of legal database instances** defined below. It follows from the declared rules. The SF0.1 dataset supplies observations about the physical layouts.

1. **Identity.** The original eight primary keys are unique and nonnullable. Facts are interpreted within one database snapshot. An order line is identified by its order and line number, and a supply offer by its part and supplier.
2. **Referential integrity.** The original foreign keys require the existence of their parents. LINEITEM references the entire part–supplier pair in PARTSUPP. Two child rows can reference the same parent and carry different facts. The graph is acyclic, and parents may exist without children. There is no fixed population, minimum number of children, or generated slot count in this model. UNF's slot bounds are a separate representation constraint.
3. **Attribute domains and joint choices.** Each attribute used in the proof has at least two admissible non-NULL values. The chosen values can occur **together** in a row, provided they satisfy key uniqueness and the references can be completed. Two values per column alone are insufficient. A fixed price formula, for example, could disallow joint choices even where each column varies. The model admits every finite instance that meets these stated constraints.
4. **Scope of business rules.** Names are descriptive rather than guaranteed identifiers. A contact number can refer to a different nation from the recorded location. PART's brand is a label that can be shared by multiple manufacturers, for example through licensing or contract manufacturing. A part records its retail price, while an order line can reflect a negotiated or historical transaction price. Lines shipped on the same date can have different processing statuses, and ship priority can vary by order. The model assumes no additional catalog-name uniqueness, generator formulas, constant columns, or independence between sets of multivalued facts. This models a broader business domain than the TPC-H population contract.

## Source keys and functional dependencies

A primary key identifies one original tuple. In each relation the listed key determines every nonkey attribute. This key table concerns the declared business model only. In the generated data, fixed catalog names and encoded customer or supplier names can act as alternate keys.

| Relation | Only candidate key under this model | Business fact |
|---|---|---|
| REGION | R_REGIONKEY | One region |
| NATION | N_NATIONKEY | One nation and its region reference |
| PART | P_PARTKEY | One part and its description |
| SUPPLIER | S_SUPPKEY | One supplier and its nation reference |
| PARTSUPP | PS_PARTKEY, PS_SUPPKEY | One supply relationship with its own price and availability |
| CUSTOMER | C_CUSTKEY | One customer and its nation reference |
| ORDERS | O_ORDERKEY | One order and its customer reference |
| LINEITEM | L_ORDERKEY, L_LINENUMBER | One line in an order and its reference to the entire part–supplier pair |

Foreign keys are inclusion constraints. For example, two orders can reference the same customer and retain different order facts. Within a joined wide layout, the shared customer key nevertheless determines the copied customer attributes. The same argument applies to a geographic entity key after its parent row has been joined.

## The four materialized designs

| Design | Main tables and intended property | Residual tables |
|---|---|---|
| UNF | ORDER_UNF holds order, customer and geography facts with seven line slots. PRODUCT_UNF holds one row per part with four supply slots and the suppliers' geography. The slot columns implement logical repeating groups in scalar MySQL columns. | CUSTOMER_RESIDUAL, SUPPLIER_RESIDUAL, NATION_RESIDUAL, REGION_RESIDUAL |
| 1NF | ORDER_LINE_FLAT has one row per order line. PRODUCT_SUPPLIER_FLAT has one row per part–supplier pair. Independent rows are atomic, while order facts depend on the order key alone and supplier/part facts depend on only part of the pair key. | ORDERS_RESIDUAL, PART_RESIDUAL, CUSTOMER_RESIDUAL, SUPPLIER_RESIDUAL, NATION_RESIDUAL, REGION_RESIDUAL |
| 2NF | ORDERS_WIDE, LINEITEM, PART, PARTSUPP and SUPPLIER_WIDE remove those partial dependencies. ORDERS_WIDE retains customer and geography facts. SUPPLIER_WIDE retains supplier geography. The resulting nonkey determinants still violate 3NF in those wide relations. | CUSTOMER_RESIDUAL, SUPPLIER_RESIDUAL, NATION_RESIDUAL, REGION_RESIDUAL |
| Eight-table reference | The original eight relations separate the remaining customer, nation and region chains and use the full original FK graph. The 4NF result below is relative to the declared business model. | None |

The composite primary keys in 1NF are (L_ORDERKEY, L_LINENUMBER) and (PS_PARTKEY, PS_SUPPKEY). Equal order aliases yield the additional (O_ORDERKEY, L_LINENUMBER) candidate key. The supply layout has four equivalent candidate keys obtained by pairing either part alias with either supplier alias. The copied order, part and supplier descriptions depend on proper subsets of these keys. The 2NF split separates each such determinant's dependent side. In ORDERS_WIDE, for example, C_CUSTKEY determines C_NAME but can appear on multiple orders. This preserves a transitive dependency while removing the line-level partial dependency.

## Why the reference layout is conditionally in 4NF

Let R denote the attribute set of one relation, K its listed key, and X any set that omits a member of K. Construct two rows that agree on every attribute in X and differ on every attribute outside X. A missing key member differs, so the rows have distinct keys. Add the parents required by both rows and reuse an existing parent whenever the reference is to the same key.

| Relation under test | Required parent rows for the two-row witness |
|---|---|
| REGION | None |
| NATION | REGION |
| PART | None |
| SUPPLIER | NATION, then REGION |
| PARTSUPP | PART and SUPPLIER, then the supplier's NATION and REGION |
| CUSTOMER | NATION, then REGION |
| ORDERS | CUSTOMER, then NATION and REGION |
| LINEITEM | ORDERS and PARTSUPP, then their parents. Create one PARTSUPP row for each distinct referenced part–supplier pair. |

The completion adds no further rows to the relation under test because the graph is acyclic. Thus X determines no attribute outside itself and is not a superkey. Every set containing K is a superkey, so K is the only minimal key. The proof derives this from legal instances, including what the foreign keys imply.

For a nontrivial MVD X ↠ Y, both Y outside X and R outside X ∪ Y are nonempty. An MVD would require a row taking the first part from one witness and the second part from the other. Neither witness is that crossed row, so the MVD fails. For example, two suppliers for the same part can have different costs without those costs being freely interchangeable. Thus, for each of the eight relations:

- The implied FDs X → Y are exactly those with Y ⊆ X or K ⊆ X.
- The implied MVDs X ↠ Y are exactly those with Y ⊆ X, X ∪ Y = R, or K ⊆ X. The first two cases are trivial. In the last case X identifies at most one row.
- Every implied nontrivial MVD has a superkey determinant. This proves 4NF **under the declared model**.

## DBGEN rules excluded from the business model

The TPC-H V3.0.1 test data generation rules (clause 4.2.3, including its referenced phone format) and bundled DBGEN source provide the evidence below. These constraints remain in the measured data.

| Relation | Verified generation rule | Effect when included |
|---|---|---|
| REGION and NATION | The fixed catalogs assign unique names to keys. NATION also assigns a fixed region to each nation. See `mk_region`, `mk_nation`, and `dists.dss`. | `R_NAME → R_REGIONKEY` and `N_NAME → N_NATIONKEY` add alternate keys. The name determinants are superkeys in those catalogs. |
| CUSTOMER | The formatted name includes the customer key. The phone prefix encodes the nation. See `mk_cust` and `gen_phone`. | `C_NAME → C_CUSTKEY` adds an alternate key. `C_PHONE → C_NATIONKEY` violates 4NF under the generation-rule model, which does not require unique complete phone numbers. |
| SUPPLIER | The formatted name includes the supplier key. The phone prefix encodes the nation. See `mk_supp` and `gen_phone`. | `S_NAME → S_SUPPKEY` adds an alternate key. `S_PHONE → S_NATIONKEY` violates 4NF for the same reason as CUSTOMER. |
| PART | `mk_part` constructs the brand code from the manufacturer index and a brand suffix. `rpb_routine` derives retail price from the part key. | `P_BRAND → P_MFGR` violates 4NF because multiple parts can share a brand. `P_PARTKEY → P_RETAILPRICE` is already key-determined. |
| ORDERS | `mk_order` sets ship priority to zero and derives order total and status from the complete lines. | `∅ → O_SHIPPRIORITY` violates 4NF because the empty set does not identify an order. Total and status are cross-relation derivations. |
| LINEITEM | `mk_order` determines status from ship date using a fixed cutoff. The generated part's retail price is positive and multiplied by quantity to obtain an exact extended price. | `L_SHIPDATE → L_LINESTATUS`, `(L_PARTKEY, L_QUANTITY) → L_EXTENDEDPRICE`, and `(L_PARTKEY, L_EXTENDEDPRICE) → L_QUANTITY` violate 4NF. Each determinant can apply to multiple lines. |
| PARTSUPP and LINEITEM | A bridge selects suppliers from the part key and an internal ordinal. Receipt date determines whether a flag is N or from the received category, which can be A or R. | The internal ordinal and the derived category do not supply these FDs over the original stored attributes. Slot bounds and date offsets alone do not establish independent MVDs. |

These identified non-superkey FDs suffice to reject 4NF for **CUSTOMER, SUPPLIER, PART, ORDERS and LINEITEM** under the generation-rule model. This is a list of counterexamples, not an exhaustive closure of the generator's constraints. The reference's 4NF classification follows from the declared business model. The [redundancy metric](EXPERIMENT_METHODOLOGY.md#logical-data-redundancy) measures added copies of original facts.

## Losslessness and coverage

Within the represented population, each partial or transitive split joins back through a key that determines the extracted side. UNF unpacks occupied slots without treating NULL padding as data. Its fixed limits apply to the supported generated population, not to arbitrarily long orders or supply lists. Covered copies of master facts agree. Residual tables retain source entities absent from the appropriate covered projection, such as customers without represented orders. The reconstruction views recover those covered and uncovered sets while preserving original identities. Combinations of part and supplier are kept as pairs.

Implementation references: [schema DDL](../sql/schema), [forward mapping](../sql/schema/forward_mapping.sql), [view construction](../scripts/tpch_queries.py), and [exact validation](../scripts/tpch_metrics.py).
