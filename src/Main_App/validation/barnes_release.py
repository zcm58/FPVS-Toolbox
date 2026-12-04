"""Member SHA-256 values from the verified Barnes EEG archive (OSF hkz75)."""

from pathlib import Path
import re

COHORT = (2, 3, 4, 6, 7, 8, 9, 10, 11, 12)
CONDITIONS = ("faces", "words_original", "words_large")
FILE_CONDITIONS = {"facesscram": "faces", "facescram": "faces", "facesram": "faces",
                   "wpwnormal": "words_original", "wpwlarge": "words_large"}


def _input_trials(folder: Path, ids):
    by_key = {}
    for path in folder.rglob("*"):
        if path.suffix.lower() != ".bdf" or path.name.startswith("._"):
            continue
        if path.name.lower() == "p07_trail02_wpwnormal.bdf":
            # The source labels the replacement "02real"; the earlier 1-second BDF has no onset.
            continue
        match = re.fullmatch(r"p(\d+)_(?:trial|trail)(\d+)(?:real)?_(.+)", path.stem, re.I)
        if not match:
            continue
        pid, repetition = map(int, match.groups()[:2])
        condition = FILE_CONDITIONS.get(re.sub("[^a-z]", "", match[3].lower()))
        if pid not in ids or condition is None:
            continue
        key = (pid, condition, repetition)
        if key in by_key:
            raise ValueError(f"Duplicate recording for Barnes participant {pid}, {condition}, trial {repetition}.")
        by_key[key] = path
    expected = {(p, c, r) for p in ids for c in CONDITIONS for r in (1, 2, 3)}
    # The sole public version of eegdata.zip lacks all three sub02 face BDFs.
    expected.difference_update((2, "faces", r) for r in (1, 2, 3))
    if set(by_key) != expected:
        raise ValueError(f"Unexpected Barnes trial coverage. Missing {sorted(expected - by_key.keys())}, extra {sorted(by_key.keys() - expected)}.")
    return by_key


BDF_SHA256 = {
    "p02_trial01_wpwlarge.bdf": "5d7379e64a732c1bec4aafd00b7a5c3374b85b3957fe13dde7c6313bd455db40",
    "p02_trial02_wpwlarge.bdf": "a60a7b139d97e6bdbfc73de6e063fea0128a3d7c189e9a85159271fb81d54104",
    "p02_trial03_wpwlarge.bdf": "9654e2944a9a620ccecda178a0815a15e21794a5159781f1c8b2ec9e4dba5b89",
    "p02_trial01_wpwnormal.bdf": "38138b40ed85e42bebcb94b0e6e9402995d620d0382df5e69c8fc207c250a644",
    "p02_trial02_wpwnormal.bdf": "48b75ac7aa1f16ef28da70667ee4bfa1d4e25cff9dae5c04b9b3708d61d0fdd5",
    "p02_trial03_wpwnormal.bdf": "df4550395ee061750e8f4b9eee82104e56a74145cee64ba9dc1a4a9e65dc0668",
    "p03_trial01_facescram.bdf": "de29c6b44621e78b57840c6f4f8d101aafabf63ce49ef9169daddd1ceb325d85",
    "p03_trial02_facescram.bdf": "07f310a392bafef3c0083de1dcbba764b9f9b40784842fd48465bf641859d762",
    "p03_trial03_facescram.bdf": "517df4c0a9f58ba702e736ec713e75fc560b004c4b2ba23daa260a8b09dc1c10",
    "p03_trial01_wpwlarge.bdf": "43b94b49c6721cbf39d2b10f35c0fd0c7da2d5ec93e3149fb43ece94d184f911",
    "p03_trial02_wpwlarge.bdf": "d3148700d763864fdeb951cab14ac466de121acb1fddc4570884c4252c26fb93",
    "p03_trial03_wpwlarge.bdf": "386e9e3d2e644d970b674ec36027ed6df155a7d42d0ae0408437a27fd2b9bc08",
    "p03_trial01_wpwnormal.bdf": "7f71834f81a17cd322860200faad2989486c2d38b46c89bebc2c10238bdb45aa",
    "p03_trial02_wpwnormal.bdf": "09a057811f40380028d97c7f3946aef0ffbeebc042cc86768016902eee1a4b01",
    "p03_trial03_wpwnormal.bdf": "a59011ccc274d9fc5252c78a5df4930a10621bba3d65d56df9b405836becd9f1",
    "p04_trial01_facescram.bdf": "da65cfb22196ce503da1b2a06dbc1fb0be5530a57085d7cf707ab27c7cc04d50",
    "p04_trial02_facescram.bdf": "c97d4683e54470d274b8a6184b728bf5fda01415716df09d7f8494844a2da835",
    "p04_trial03_facescram.bdf": "8791d089a7c29094627d065f8dbd39e95f57a5e09b9abdc5f2c1fe90f9d4fc6f",
    "p04_trial01_wpwlarge.bdf": "4499c104ec3c4054a6ad1f236f44d01d4df9e8baaa456946b1249eb6ff8dd695",
    "p04_trial02_wpwlarge.bdf": "f79574992c17849fea263b1aea561ee09fdcf4d2993073914155c0489faf3f48",
    "p04_trial03_wpwlarge.bdf": "e5f5c9181cf323539a86dfe0526e5f8c073b701050c8db420bf675ca947ff951",
    "p04_trial01_wpwnormal.bdf": "03f12bdca3e117a1072bb9bc028b967518b16ebfb5e4283b5699798e487c6768",
    "p04_trial02_wpwnormal.bdf": "c3e9d633fad871996d0da19ec9ed52805746579010d850e726dc893fdfe591ee",
    "p04_trial03_wpwnormal.bdf": "dab7fa9cfd0ced0a21bef9896e1aea4ad9b5d807014c28bb636bbbefbe366c14",
    "p06_trial01_facescram.bdf": "12f70e2f9bc88bbbcbde9ed8f2b6c0deac8be79a7692166e8d2de399f0cb66e6",
    "p06_trial02_facescram.bdf": "fcdf47045a954f3b342ea8cfe8e8666e08d141dc5b20bbb85196f12f92abc39f",
    "p06_trial03_facescram.bdf": "8ce90ccb349c35261ef6a73c7c0815ac85d8416e20d71bd536f7de61c45ff460",
    "p06_trial01_wpwlarge.bdf": "4f5cee31145a1b505cd4a9a503136e6470cadc7da9a4eaffc0872300dc9ff37a",
    "p06_trial02_wpwlarge.bdf": "12db4742271c707382dd48fe7dd3c2b9275e749f882c16f729af7ec2ec40d412",
    "p06_trial03_wpwlarge.bdf": "4d1d2138ce0321215389f6c173947b46bce16c876f9beb5f4cd310b34c23bef4",
    "p06_trial01_wpwnormal.bdf": "0d7f622aaefaa7f85bf6edd33b9a48167944886bbcca4f8c153f15e69b7dedd6",
    "p06_trial02_wpwnormal.bdf": "a577a8a0b51a02175b63824bb5f063fa51d78bd20d087c906b5ce166ad233c11",
    "p06_trial03_wpwnormal.bdf": "afaf7985b9fd0fac4f724470189f417b4f869164e5550b2b87b4c680376087a7",
    "p07_trail01_facescram.bdf": "7ace5bb395ce62f87afa52ffd319f28a470fb6aac1c488030e49c1512e2fecc5",
    "p07_trail02_facescram.bdf": "0464ec13cdab43754971c5b1d3a315afc8a7c5cbd1aa763f00efd74a703fd989",
    "p07_trail03_facescram.bdf": "8bde0099d2163adc5a858dad14cee5cd09cf6a7fa3ba64ca961bacd08a53b7d8",
    "p07_trial01_wpwlarge.bdf": "f50e704cb10be86a685313cb629e8ed720b433a15c204e3d8487ce888bd3fca4",
    "p07_trial02_wpwlarge.bdf": "fe5ab740ab0f1c111c3fb9c15a498c16276ad32889b2c4936a3a032435ec1ce1",
    "p07_trial03_wpwlarge.bdf": "3e023d953d23f7bf7e04d42f9d6616104c5263bc9f0ad479f570b9ae863a8772",
    "p07_trail01_wpwnormal.bdf": "f17e609b082983ea2fb3fd98452367a5fe082890e8e51183ba46d15b18aff4bb",
    "p07_trail02real_wpwnormal.bdf": "4320345c44f48effc33be75cb0c572de5d7841bb28c9b673d3b8a2f31b2827b9",
    "p07_trail03_wpwnormal.bdf": "36ed0601da3ebbaa494525b9fa53bde8e7362b6e3e1cfb4f7d05cd28a463232f",
    "p08_trail01_facesram.bdf": "8e5c154740755dabcb29fa8f5f8b5c7a4dfa08ad8d61b7fd79943d164c58cb29",
    "p08_trail02_facesram.bdf": "ed50e01b016d10215c560d9886a34276048e869181c02b70b041c804385cdb4a",
    "p08_trail03_facesram.bdf": "ffa4bfe8bce6a7724ed2dd31dd697ac03ac4c2bb997b8c5d2281a1adb3b1d855",
    "p08_trail01_wpwlarge.bdf": "16f348662f7be001893a04fbdd6761bbbf463c328d88a6518792332729636c91",
    "p08_trail02_wpwlarge.bdf": "15945deefa923ee70bf385d45b94f25ebc7514bbdfdaa236d84282555d0c1af5",
    "p08_trail03_wpwlarge.bdf": "78a78784e5822130f961eb08900f4aff0808bb15fe7bbcbf6cfcfd51258d28d7",
    "p08_trail01_wpwnormal.bdf": "8242be32ee5be8799ee311409b0896cb2965d8bc87fbb15b044099bb69232ab8",
    "p08_trail02_wpwnormal.bdf": "455c168fd7ee6a99c8507e135f99abfe34e541e4b3f698ec187be18917616eac",
    "p08_trail03_wpwnormal.bdf": "86f705c095a0a459fde9097b111e99b712bbdc2a2e531e46b5fb6f63fab9a9d8",
    "p09_trial01_facesram.bdf": "8f65235aca7387d9a5981c8482750539dd003a504ffc7228a9210ee549b738af",
    "p09_trial02_facesram.bdf": "c40177ef86e3625f2fe8740857d8bfd64d92ea8a995a4528daf0d3d3288941e2",
    "p09_trial03_facesram.bdf": "8e66200ebdf6844a1d96087aa1b263f120be1eb3af26c1ffabd2bed87eeab4f6",
    "p09_trial01_wpwlarge.bdf": "ad5b17d04fa94146268ffd7900caa98af7633c7e3b8b51aaa7a4e4bcbc996978",
    "p09_trial02_wpwlarge.bdf": "ffb3e11038726f667b8e3dae42c3560621c2bc0713b60025f872049e3d628731",
    "p09_trial03_wpwlarge.bdf": "a435ac203aeda9d77c7fd0864fc7e4db7a1282adaaad0295ca18f0742c3b632c",
    "p09_trial01_wpwnormal.bdf": "6563582858d32a5b2dde2d6a1a767b24de50b9773317a088b5cefa5b85967a43",
    "p09_trial02_wpwnormal.bdf": "3b60c8475efedccd49c6d8a0220f57d27505d11cdf77390e4c50d3397f684a18",
    "p09_trial03_wpwnormal.bdf": "8c943c579a9324cdd0f4623108db86ea479c199c08137a751d07b0206e14387c",
    "p10_trial01_facescram.bdf": "68bbcdc48b35b9d6fff91de051322c8b765b62cdb08d55a140bf0f357a4e4be6",
    "p10_trial02_facescram.bdf": "3526ba596d91cb0cbdfa3275de54772c2a7233b43d27d7317bdef9b5733aadd7",
    "p10_trial03_facescram.bdf": "a1e94e90bb798a458497a251463772d7d5a6f015bad4c551ce03e178d6054db3",
    "p10_trial01_wpwlarge.bdf": "82cbb390a41fd9f56bbf4c815d83561d6971279fa18dca041c219f226a6585d5",
    "p10_trial02_wpwlarge.bdf": "42e068112777cde42c8c0452c489d4063e830bbda1e711e840ef521b910ee1db",
    "p10_trial03_wpwlarge.bdf": "a5cb4a604d06ca9c95307bdd1716d13b55a4e396e5f82c425865a7338916473a",
    "p10_trial01_wpwnormal.bdf": "88d11b8cfedd2811f7a48ea9857f6cbb8b7de71c15e8ed5348e04bdb67165bf1",
    "p10_trial02_wpwnormal.bdf": "ac061d66221344836bcf2f7bf57576eeedf1e8f2dc130130d03a6d079dc24e40",
    "p10_trial03_wpwnormal.bdf": "6a2c03837f2c9bd7f028d59b081b9aa7072bc9a0c004b90ba5d8dfaba6b15b2b",
    "p11_trial01_facesscram.bdf": "14c28e9abcbbaaf85f4c3582316266fee846bf3d81fd0145e0a814df53fff95c",
    "p11_trial02_facesscram.bdf": "e2dcd460f1a7872d123f3bfbde0048bb75bfeb881d49a4066c3d3901ff6c143e",
    "p11_trial03_facesscram.bdf": "7fef790968393ebe44c9ed4a0c70e163588acc332fcbb68941483bc3a3d27db0",
    "p11_trial01_wpwlarge.bdf": "055a1b14b714cd8e31323636f9cb80f891dbae84a4ebdb5eff0ff31bd3f37e50",
    "p11_trial02_wpwlarge.bdf": "6eca8429b581a2559f3bf1e24ad3531c0541e8191652b662fde32ca74caf1268",
    "p11_trial03_wpwlarge.bdf": "21dbe3790706d2a07c5a1d15daef13338fa33ce81107cae527db31d73478e669",
    "p11_trial01_wpwnormal.bdf": "f8438822ea01f56d13616249f5b6d6258283ccf8e60d7a8d1a2e7149d96a31fc",
    "p11_trial02_wpwnormal.bdf": "464ee94365391e38970e594eb231c7c8f3df30ce3d2f6d24575f7454581e5366",
    "p11_trial03_wpwnormal.bdf": "ef35f4f765a6e6378c3545a67363f4112259cbcfa2643df9b8567037cb8e9069",
    "p12_trial01_facesram.bdf": "cd18050525575c0cc5afe12895a4c207fac1d0e4b774bc00a1620f1dc8f475cb",
    "p12_trial02_facesram.bdf": "c75d2982be41a9d4796e108ac3de0014c317696d88055137212afd14764fbe21",
    "p12_trial03_facesram.bdf": "c8430ac2aa2ed0328dbafa6619ac8e83c3b339f76be4473d49c2fe912c56a79e",
    "p12_trial01_wpwlarge.bdf": "4a4ea1de8d4861b3882b97fd9701059a2f4d986573d76806ed2a51506353f22a",
    "p12_trial02_wpwlarge.bdf": "259a6c03ca9185b89e83363261a0bc16912b22fc851dce2cbce7555ba8e45916",
    "p12_trial03_wpwlarge.bdf": "cb6c82ee1b3a8324ee574122f91241e748c22bb3580eab64903a98b867ba6eff",
    "p12_trial01_wpwnormal.bdf": "ec40d698d76c78ef9d10cfc94c3f5c81581b7e84f3a6a8148a34f5ced56d0789",
    "p12_trial02_wpwnormal.bdf": "0174064f1725c12a984f358420caa9d917a59261b8aa94dd65505cab60ba2e0f",
    "p12_trial03_wpwnormal.bdf": "f00dddaa3056189db67e6c82e63e83fd3771049687b8de2f769f651de6e7fcc9",
}
