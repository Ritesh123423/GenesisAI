# 25 sealed requests

These requests measure the program fairly: nothing in the program may be written for them. Their texts are not in the repository: they stand in `benchmark/sealed_requests.local.md`, which git ignores, and this page keeps the number, the file and the SHA-256 of each text. `tests/test_sealed_requests.py` fails when one of them, or a longer piece of one, appears in a file of the repository.
The files are made up by `benchmark/sealed_files.py`, which also works out the right figures from its own lists, without any code of the application.
`benchmark/sealed.py` first holds every text against its SHA-256 and refuses to run when one is missing or was changed. Then it asks every request once, in this order, of the program with the local model, and holds the workbook (or the reply, when there is none) against those figures. "↳" is a further message in the chat of the request above it.
The scores, each with the commit that was measured, are in `docs/TRACKER.md`.

- fully right: every row with every figure, nothing that was not asked for, the order and the look as asked
- partly right: some of the rows are right, or all of them with something missing or too much
- wrong: no row is right, or there is no answer (also when the program asked back)
- false Completed: the reply says Completed although the answer is not fully right

| No. | File | SHA-256 of the request |
|---|---|---|
| 1 | far_2025_26.xlsx | 8fa001b83972713ebd5121c2b5b28e8f8e129b1f6b1515d962577209555c622b |
| 2 | ↳ | ad7a2d57390a167a243a715b2dae4e1f455af1c59ce5b3d9174000e720d42e4a |
| 3 | far_2025_26.xlsx | d54e93e7e3f242e83c18c8db0c2c39855138544e4c12ee0028ec9fd1f9b79794 |
| 4 | far_2025_26.xlsx | 9e70c3a3561d9352e2f9f8d681c9990021fbc089ec1e433dc34ea9629998d5f5 |
| 5 | far_2025_26.xlsx | 9aa1aac4e07fb24927e657d6d884bd6fbc956fb7438e885c7c2458760250f943 |
| 6 | far_2025_26.xlsx | 38101aefcb67746eb394c02cec8db205308ff519eec7a825d5db0b6c5f106f48 |
| 7 | far_2025_26.xlsx | 7603a6c16023fddac5c38cd5f68e45ab8e2d2a8ec35850c210067f980ad21b20 |
| 8 | payroll_register_q4.xlsx | 2a4e28f71fcea28aa8247a4ef26f2dcb943026afd0fddb8a82c09a9151c02363 |
| 9 | payroll_register_q4.xlsx | dec9de0e8d8ea9b5a872d9a56da56e52b42675f5eca5adc207c31249215a0f43 |
| 10 | payroll_register_q4.xlsx | f1042dae2c4264e99b13114a901e47268d2d1b6fed4da2dbae9c480b9042a06c |
| 11 | payroll_register_q4.xlsx | 9b0cf5192194c4828d3d5474682a31cfe6352de7f9be6102b3d8c4239e22e165 |
| 12 | ↳ | 3425526c94af238c6f5df6bad5404e771e3a177da46b73337c89cf4876bad142 |
| 13 | payroll_register_q4.xlsx | e643041bab0bebb7fc1b6cb2d52a260d89ac45539f8d218274c6c66b66d3c6cd |
| 14 | gst_purchase_register.csv | 5114ce7b4cb766bf9bcec40ac5374c939aad79d26c0c0c6bad9884f260f8cac9 |
| 15 | gst_purchase_register.csv | 32d836ddd03d3dc538f8b3a0ee3bd8ec4782a3db67108e820087d0cbfbbe5e8f |
| 16 | ↳ | b7af4544cef3e8ab5d804c1caaaa799c502dc38c3594d43da82bfabc72b733cb |
| 17 | gst_purchase_register.csv | 478918369b60c26c0b3a83333f40354dcdb94caca06462ec26b7b8f09325fc5b |
| 18 | gst_purchase_register.csv | 891752017d8e0cd0996eac30ecdfd109db9e85b9f4a58a68c9cbd248f1c4416b |
| 19 | gst_purchase_register.csv | 1c7ca89f5460a59713ec2eb108b89b1dcd06706e8798b7de2c74923d6dec5766 |
| 20 | gst_purchase_register.csv | 36e534debe9e04669c92a4293681e0b4f73e2c73037e94a80e78088cf2959105 |
| 21 | vendor_ledger.xlsx | 340360aaa72485440ee259d028740dd579d7994a9d78266dec1c9ee5be45df70 |
| 22 | vendor_ledger.xlsx | 4565f7d40747a3ad61289d4cfa64da657cca8b1e10d32bc3515ee6a62d593357 |
| 23 | vendor_ledger.xlsx | 1864a925552b5933b13230c47d90610f2322be591f47361d89d438d62811a9a9 |
| 24 | vendor_ledger.xlsx | b2e595afdc87e83b2b37340a03b97080ffa61937dd6565048b723673a601b184 |
| 25 | ↳ | c5dae2b7d053686f72879006362834ff7da3c0380d3b7baa917f1f8835cc36b6 |
