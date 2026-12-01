"""OSF-published SHA-256 identities for the supported release files."""

from .rifon_manifest import RIFON_XP2

# Legacy command-line aliases for the original 301 comparison.
REFERENCE_NAMES = {
    "50": ("reference_header.lw6", "reference_spectrum.mat"),
    "51": ("reference_51_header.lw6", "reference_51_spectrum.mat"),
}
FILES = {
    role.replace("reference_50_", "reference_"): (identifier, digest)
    for role, (identifier, _, digest) in RIFON_XP2["301"].items()
}


# Reviewed EEGLAB release https://osf.io/syp3d/ (participant 034 has a companion).
BAKER_FILES = {
    "001_0.1_100_epoched_ica_pruned_chaninterp.set": "6e57e81354c46e3121367c446474a7e215302168c1a913a959dd9f083203ec4a",
    "002_0.1_100_epoched_ica_pruned_chaninterp.set": "5bf0d6abbbaefb7b92fb3c6f3adba0ddea8087fa076fe506960b8fba81cebda4",
    "004_0.1_100_epoched_ica_pruned_chaninterp.set": "44b852f8b1ceeb0a50267c235323a7709e14e00ed25eec6f70c178d4132092be",
    "005_0.1_100_epoched_ica_pruned_chaninterp.set": "f0714c8571caa2a08521e4ab5358d99088de25758743b82525a6c0b3d3f8f704",
    "006_0.1_100_epoched_ica_pruned_chaninterp.set": "ad71dfab9ceb98b1cf9159ab462391536286818a062211f4a9d34775eab52be9",
    "007_0.1_100_epoched_ica_pruned_chaninterp.set": "7b3120ba1483d1bdb9ab779427690f115fd8c5ccc116e20e4cfe2d401977d561",
    "008_0.1_100_epoched_ica_pruned_chaninterp.set": "5748d9efbde78f39995bb1484ea91ee64f4ad1ed74f0c94efd7e510be555b0a9",
    "009_0.1_100_epoched_ica_pruned_chaninterp.set": "6987b7798c5aa5b82d5358fddb71a5fc73731252fe16701470fe511080ca427b",
    "010_0.1_100_epoched_ica_pruned_chaninterp.set": "0f0264d2a9494725d2689222d2ae7ae7af383f64ebea592625129d957f1427e2",
    "011_0.1_100_epoched_ica_pruned_chaninterp.set": "93af4cfe5714d902112691ca2b2020af575548681b50b91943bd719c4d9d5b7a",
    "012_0.1_100_epoched_ica_pruned_chaninterp.set": "6849fb73a6264942dfdf175c2ddcfff45c75748db73b8bbbd91fd1d3abb83684",
    "013_0.1_100_epoched_ica_pruned_chaninterp.set": "af9c052d12efd9bb8c9fe9dedb4569737809a4851331566d5aa907eda03425f9",
    "014_0.1_100_epoched_ica_pruned_chaninterp.set": "3970840f08c585d4afc19bee88ead8d2ce3bfdaf9b610afe04506969c8018d5d",
    "016_0.1_100_epoched_ica_pruned_chaninterp.set": "ba1d2c4003fa37fba661c5f4cfdeeb3fb1ec08b445237f26fb775dcdd6e38512",
    "017_0.1_100_epoched_ica_pruned_chaninterp.set": "3dcd19c44abb7a8643ef6a6f835bff42b16dcb31134f53bdc01eaec834486be1",
    "018_0.1_100_epoched_ica_pruned_chaninterp.set": "da3acf901d8bd2149d63f2be718b98218881f50a955ddc876f9ab63439c6dcda",
    "019_0.1_100_epoched_ica_pruned_chaninterp.set": "62b1779e7152e7b04207345d42b5758854bf32dc81e338ab94f19907620a0e0e",
    "020_0.1_100_epoched_ica_pruned_chaninterp.set": "6985084d54fd27e79d30fa10f4dda8d3647d0c0b5d801d3a2cde3009dd60bf57",
    "021_0.1_100_epoched_ica_pruned_chaninterp.set": "21536679a7542787ffbf741af982fc05a361580027beb543592e6cd0d794da05",
    "022_0.1_100_epoched_ica_pruned_chaninterp.set": "4db68ac1dae5a64a463c3f42fd5bfb5dc7bb162dae7c3128e962db7882d63281",
    "024_0.1_100_epoched_ica_pruned_chaninterp.set": "836e575fc75e5836441b5d260644346ea7815da015e14003fe71fb93de184ee0",
    "025_0.1_100_epoched_ica_pruned_chaninterp.set": "6cc63e3bbea959cb473f2a92a705d1fbc81866197c8fb6622f712802cfb89cee",
    "026_0.1_100_epoched_ica_pruned_chaninterp.set": "f780089ec9c08581e7cd367f4133538b9e77fe0646c790640fa0edba19ff50cc",
    "028_0.1_100_epoched_ica_pruned_chaninterp.set": "39c22056c08bc11819cbcb697d11fb867cd3070b7743a5d7433de76f774d7c89",
    "029_0.1_100_epoched_ica_pruned_chaninterp.set": "23a2d75b09a8c612639a2574cf458bc99097027be1ec0c7ff3279daea04f59ae",
    "030_0.1_100_epoched_ica_pruned_chaninterp.set": "2b53fa2998cd86b9a7d20b4ef44b17c433709756f1defea6cceb8319f4cca120",
    "031_0.1_100_epoched_ica_pruned_chaninterp.set": "07c3244e6ce55d74f70120b3377d92e1bf883d56d340a2c4f94e88f30d444edc",
    "032_0.1_100_epoched_ica_pruned_chaninterp.set": "ffb1d38ee7428dbff939019b6e09a02b9119abd49f21e764dde8bf510d3bbf20",
    "033_0.1_100_epoched_ica_pruned_chaninterp.set": "5ab5e023b16ace188a43bd46e698b92da18d3ef69286c17d117b3756098de361",
    "034_0.1_100_epoched_ica_pruned_chaninterp.fdt": "0d8d18107259aece686cd0f10d4cb7324462df94cd6fe931e710209495d4d942",
    "034_0.1_100_epoched_ica_pruned_chaninterp.set": "03ab6fda4eaf93c9bbfcdd20c12ab7a145329b4a6bd88846979bbad8d1180c4c",
    "036_0.1_100_epoched_ica_pruned_chaninterp.set": "a254f4689b369d51e066bfdff73ae30c5c55f0809a0c0dc612f136bc9d682e28",
    "037_0.1_100_epoched_ica_pruned_chaninterp.set": "adbe533f41362ab0a947e093f59faa155c586ef3f52208c8cebd43cf1b7372c7",
    "038_0.1_100_epoched_ica_pruned_chaninterp.set": "862fa82a1cc6b8569d7240e2e0fe1be7794fa7ca40c8f0e29f0d2c55eac302f5",
    "039_0.1_100_epoched_ica_pruned_chaninterp.set": "53ee4bcf97e3ef14935c60fb705b5d57dd843e9fbb2e225473f08b00bf4824fb",
    "041_0.1_100_epoched_ica_pruned_chaninterp.set": "a2177f5d7caf93a2a6878a70e95bdcb155bb35444f10e4782547c825994df8ee",
    "042_0.1_100_epoched_ica_pruned_chaninterp.set": "c4794777c1521aa381d1309948b4de458df704b7c03ac5231cec8e0e35490f28",
    "043_0.1_100_epoched_ica_pruned_chaninterp.set": "4cadd9ba1898c4a3d0af5447df14c134463ca90952c9740e6bc42cd1b91b449e",
    "044_0.1_100_epoched_ica_pruned_chaninterp.set": "1885c9d093de0705bd0e97474da6a844d1b7cb4703274348a07e5bc6a134dc53",
    "045_0.1_100_epoched_ica_pruned_chaninterp.set": "ae35a9a794ce773dac5d0291fe27a19841073ccc34e5afa81d2e9b6bf2492479",
    "046_0.1_100_epoched_ica_pruned_chaninterp.set": "26dd9c6b921cbb3bdaa3f44176c44dd51c568a5db78d57828c4f87773ddef81d",
    "047_0.1_100_epoched_ica_pruned_chaninterp.set": "cf25f59afdb9fb6ff4fb9a4312983afc4fada9ce9c8f2c59cc3322e7218fa0f1",
    "048_0.1_100_epoched_ica_pruned_chaninterp.set": "411061fad6f0bc6595a64e12af8b85bc165933ad46028f9bcd1b07e069ac5d2b",
    "049_0.1_100_epoched_ica_pruned_chaninterp.set": "3184e57697819016898b64933430462cff39ad238a578dc248e616aa87fa73ba",
    "050_0.1_100_epoched_ica_pruned_chaninterp.set": "2e899cce112abf4175471fae67c5f9119b1e469cd504e13186a6f550812ebc8b",
    "051_0.1_100_epoched_ica_pruned_chaninterp.set": "86ffd1a87c0dc611f9b3359f5a88dd1f37ce3536c2922c0822bbbc353a76d808",
    "052_0.1_100_epoched_ica_pruned_chaninterp.set": "44a372a266b0daf04e855b698f5f556c77d2aa9810748d709cb1c5b114788fca",
    "053_0.1_100_epoched_ica_pruned_chaninterp.set": "e11764cd29e67184b3a2b31e0fc33799c94ec8a078ffbeede2911c0166aa8f3a",
}
