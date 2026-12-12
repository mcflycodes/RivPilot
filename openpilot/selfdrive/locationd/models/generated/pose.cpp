#include "pose.h"

namespace {
#define DIM 18
#define EDIM 18
#define MEDIM 18
typedef void (*Hfun)(double *, double *, double *);
const static double MAHA_THRESH_4 = 7.814727903251177;
const static double MAHA_THRESH_10 = 7.814727903251177;
const static double MAHA_THRESH_13 = 7.814727903251177;
const static double MAHA_THRESH_14 = 7.814727903251177;

/******************************************************************************
 *                      Code generated with SymPy 1.14.0                      *
 *                                                                            *
 *              See http://www.sympy.org/ for more information.               *
 *                                                                            *
 *                         This file is part of 'ekf'                         *
 ******************************************************************************/
void err_fun(double *nom_x, double *delta_x, double *out_7289898243641947259) {
   out_7289898243641947259[0] = delta_x[0] + nom_x[0];
   out_7289898243641947259[1] = delta_x[1] + nom_x[1];
   out_7289898243641947259[2] = delta_x[2] + nom_x[2];
   out_7289898243641947259[3] = delta_x[3] + nom_x[3];
   out_7289898243641947259[4] = delta_x[4] + nom_x[4];
   out_7289898243641947259[5] = delta_x[5] + nom_x[5];
   out_7289898243641947259[6] = delta_x[6] + nom_x[6];
   out_7289898243641947259[7] = delta_x[7] + nom_x[7];
   out_7289898243641947259[8] = delta_x[8] + nom_x[8];
   out_7289898243641947259[9] = delta_x[9] + nom_x[9];
   out_7289898243641947259[10] = delta_x[10] + nom_x[10];
   out_7289898243641947259[11] = delta_x[11] + nom_x[11];
   out_7289898243641947259[12] = delta_x[12] + nom_x[12];
   out_7289898243641947259[13] = delta_x[13] + nom_x[13];
   out_7289898243641947259[14] = delta_x[14] + nom_x[14];
   out_7289898243641947259[15] = delta_x[15] + nom_x[15];
   out_7289898243641947259[16] = delta_x[16] + nom_x[16];
   out_7289898243641947259[17] = delta_x[17] + nom_x[17];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_4916988739356334966) {
   out_4916988739356334966[0] = -nom_x[0] + true_x[0];
   out_4916988739356334966[1] = -nom_x[1] + true_x[1];
   out_4916988739356334966[2] = -nom_x[2] + true_x[2];
   out_4916988739356334966[3] = -nom_x[3] + true_x[3];
   out_4916988739356334966[4] = -nom_x[4] + true_x[4];
   out_4916988739356334966[5] = -nom_x[5] + true_x[5];
   out_4916988739356334966[6] = -nom_x[6] + true_x[6];
   out_4916988739356334966[7] = -nom_x[7] + true_x[7];
   out_4916988739356334966[8] = -nom_x[8] + true_x[8];
   out_4916988739356334966[9] = -nom_x[9] + true_x[9];
   out_4916988739356334966[10] = -nom_x[10] + true_x[10];
   out_4916988739356334966[11] = -nom_x[11] + true_x[11];
   out_4916988739356334966[12] = -nom_x[12] + true_x[12];
   out_4916988739356334966[13] = -nom_x[13] + true_x[13];
   out_4916988739356334966[14] = -nom_x[14] + true_x[14];
   out_4916988739356334966[15] = -nom_x[15] + true_x[15];
   out_4916988739356334966[16] = -nom_x[16] + true_x[16];
   out_4916988739356334966[17] = -nom_x[17] + true_x[17];
}
void H_mod_fun(double *state, double *out_3968792597216084608) {
   out_3968792597216084608[0] = 1.0;
   out_3968792597216084608[1] = 0.0;
   out_3968792597216084608[2] = 0.0;
   out_3968792597216084608[3] = 0.0;
   out_3968792597216084608[4] = 0.0;
   out_3968792597216084608[5] = 0.0;
   out_3968792597216084608[6] = 0.0;
   out_3968792597216084608[7] = 0.0;
   out_3968792597216084608[8] = 0.0;
   out_3968792597216084608[9] = 0.0;
   out_3968792597216084608[10] = 0.0;
   out_3968792597216084608[11] = 0.0;
   out_3968792597216084608[12] = 0.0;
   out_3968792597216084608[13] = 0.0;
   out_3968792597216084608[14] = 0.0;
   out_3968792597216084608[15] = 0.0;
   out_3968792597216084608[16] = 0.0;
   out_3968792597216084608[17] = 0.0;
   out_3968792597216084608[18] = 0.0;
   out_3968792597216084608[19] = 1.0;
   out_3968792597216084608[20] = 0.0;
   out_3968792597216084608[21] = 0.0;
   out_3968792597216084608[22] = 0.0;
   out_3968792597216084608[23] = 0.0;
   out_3968792597216084608[24] = 0.0;
   out_3968792597216084608[25] = 0.0;
   out_3968792597216084608[26] = 0.0;
   out_3968792597216084608[27] = 0.0;
   out_3968792597216084608[28] = 0.0;
   out_3968792597216084608[29] = 0.0;
   out_3968792597216084608[30] = 0.0;
   out_3968792597216084608[31] = 0.0;
   out_3968792597216084608[32] = 0.0;
   out_3968792597216084608[33] = 0.0;
   out_3968792597216084608[34] = 0.0;
   out_3968792597216084608[35] = 0.0;
   out_3968792597216084608[36] = 0.0;
   out_3968792597216084608[37] = 0.0;
   out_3968792597216084608[38] = 1.0;
   out_3968792597216084608[39] = 0.0;
   out_3968792597216084608[40] = 0.0;
   out_3968792597216084608[41] = 0.0;
   out_3968792597216084608[42] = 0.0;
   out_3968792597216084608[43] = 0.0;
   out_3968792597216084608[44] = 0.0;
   out_3968792597216084608[45] = 0.0;
   out_3968792597216084608[46] = 0.0;
   out_3968792597216084608[47] = 0.0;
   out_3968792597216084608[48] = 0.0;
   out_3968792597216084608[49] = 0.0;
   out_3968792597216084608[50] = 0.0;
   out_3968792597216084608[51] = 0.0;
   out_3968792597216084608[52] = 0.0;
   out_3968792597216084608[53] = 0.0;
   out_3968792597216084608[54] = 0.0;
   out_3968792597216084608[55] = 0.0;
   out_3968792597216084608[56] = 0.0;
   out_3968792597216084608[57] = 1.0;
   out_3968792597216084608[58] = 0.0;
   out_3968792597216084608[59] = 0.0;
   out_3968792597216084608[60] = 0.0;
   out_3968792597216084608[61] = 0.0;
   out_3968792597216084608[62] = 0.0;
   out_3968792597216084608[63] = 0.0;
   out_3968792597216084608[64] = 0.0;
   out_3968792597216084608[65] = 0.0;
   out_3968792597216084608[66] = 0.0;
   out_3968792597216084608[67] = 0.0;
   out_3968792597216084608[68] = 0.0;
   out_3968792597216084608[69] = 0.0;
   out_3968792597216084608[70] = 0.0;
   out_3968792597216084608[71] = 0.0;
   out_3968792597216084608[72] = 0.0;
   out_3968792597216084608[73] = 0.0;
   out_3968792597216084608[74] = 0.0;
   out_3968792597216084608[75] = 0.0;
   out_3968792597216084608[76] = 1.0;
   out_3968792597216084608[77] = 0.0;
   out_3968792597216084608[78] = 0.0;
   out_3968792597216084608[79] = 0.0;
   out_3968792597216084608[80] = 0.0;
   out_3968792597216084608[81] = 0.0;
   out_3968792597216084608[82] = 0.0;
   out_3968792597216084608[83] = 0.0;
   out_3968792597216084608[84] = 0.0;
   out_3968792597216084608[85] = 0.0;
   out_3968792597216084608[86] = 0.0;
   out_3968792597216084608[87] = 0.0;
   out_3968792597216084608[88] = 0.0;
   out_3968792597216084608[89] = 0.0;
   out_3968792597216084608[90] = 0.0;
   out_3968792597216084608[91] = 0.0;
   out_3968792597216084608[92] = 0.0;
   out_3968792597216084608[93] = 0.0;
   out_3968792597216084608[94] = 0.0;
   out_3968792597216084608[95] = 1.0;
   out_3968792597216084608[96] = 0.0;
   out_3968792597216084608[97] = 0.0;
   out_3968792597216084608[98] = 0.0;
   out_3968792597216084608[99] = 0.0;
   out_3968792597216084608[100] = 0.0;
   out_3968792597216084608[101] = 0.0;
   out_3968792597216084608[102] = 0.0;
   out_3968792597216084608[103] = 0.0;
   out_3968792597216084608[104] = 0.0;
   out_3968792597216084608[105] = 0.0;
   out_3968792597216084608[106] = 0.0;
   out_3968792597216084608[107] = 0.0;
   out_3968792597216084608[108] = 0.0;
   out_3968792597216084608[109] = 0.0;
   out_3968792597216084608[110] = 0.0;
   out_3968792597216084608[111] = 0.0;
   out_3968792597216084608[112] = 0.0;
   out_3968792597216084608[113] = 0.0;
   out_3968792597216084608[114] = 1.0;
   out_3968792597216084608[115] = 0.0;
   out_3968792597216084608[116] = 0.0;
   out_3968792597216084608[117] = 0.0;
   out_3968792597216084608[118] = 0.0;
   out_3968792597216084608[119] = 0.0;
   out_3968792597216084608[120] = 0.0;
   out_3968792597216084608[121] = 0.0;
   out_3968792597216084608[122] = 0.0;
   out_3968792597216084608[123] = 0.0;
   out_3968792597216084608[124] = 0.0;
   out_3968792597216084608[125] = 0.0;
   out_3968792597216084608[126] = 0.0;
   out_3968792597216084608[127] = 0.0;
   out_3968792597216084608[128] = 0.0;
   out_3968792597216084608[129] = 0.0;
   out_3968792597216084608[130] = 0.0;
   out_3968792597216084608[131] = 0.0;
   out_3968792597216084608[132] = 0.0;
   out_3968792597216084608[133] = 1.0;
   out_3968792597216084608[134] = 0.0;
   out_3968792597216084608[135] = 0.0;
   out_3968792597216084608[136] = 0.0;
   out_3968792597216084608[137] = 0.0;
   out_3968792597216084608[138] = 0.0;
   out_3968792597216084608[139] = 0.0;
   out_3968792597216084608[140] = 0.0;
   out_3968792597216084608[141] = 0.0;
   out_3968792597216084608[142] = 0.0;
   out_3968792597216084608[143] = 0.0;
   out_3968792597216084608[144] = 0.0;
   out_3968792597216084608[145] = 0.0;
   out_3968792597216084608[146] = 0.0;
   out_3968792597216084608[147] = 0.0;
   out_3968792597216084608[148] = 0.0;
   out_3968792597216084608[149] = 0.0;
   out_3968792597216084608[150] = 0.0;
   out_3968792597216084608[151] = 0.0;
   out_3968792597216084608[152] = 1.0;
   out_3968792597216084608[153] = 0.0;
   out_3968792597216084608[154] = 0.0;
   out_3968792597216084608[155] = 0.0;
   out_3968792597216084608[156] = 0.0;
   out_3968792597216084608[157] = 0.0;
   out_3968792597216084608[158] = 0.0;
   out_3968792597216084608[159] = 0.0;
   out_3968792597216084608[160] = 0.0;
   out_3968792597216084608[161] = 0.0;
   out_3968792597216084608[162] = 0.0;
   out_3968792597216084608[163] = 0.0;
   out_3968792597216084608[164] = 0.0;
   out_3968792597216084608[165] = 0.0;
   out_3968792597216084608[166] = 0.0;
   out_3968792597216084608[167] = 0.0;
   out_3968792597216084608[168] = 0.0;
   out_3968792597216084608[169] = 0.0;
   out_3968792597216084608[170] = 0.0;
   out_3968792597216084608[171] = 1.0;
   out_3968792597216084608[172] = 0.0;
   out_3968792597216084608[173] = 0.0;
   out_3968792597216084608[174] = 0.0;
   out_3968792597216084608[175] = 0.0;
   out_3968792597216084608[176] = 0.0;
   out_3968792597216084608[177] = 0.0;
   out_3968792597216084608[178] = 0.0;
   out_3968792597216084608[179] = 0.0;
   out_3968792597216084608[180] = 0.0;
   out_3968792597216084608[181] = 0.0;
   out_3968792597216084608[182] = 0.0;
   out_3968792597216084608[183] = 0.0;
   out_3968792597216084608[184] = 0.0;
   out_3968792597216084608[185] = 0.0;
   out_3968792597216084608[186] = 0.0;
   out_3968792597216084608[187] = 0.0;
   out_3968792597216084608[188] = 0.0;
   out_3968792597216084608[189] = 0.0;
   out_3968792597216084608[190] = 1.0;
   out_3968792597216084608[191] = 0.0;
   out_3968792597216084608[192] = 0.0;
   out_3968792597216084608[193] = 0.0;
   out_3968792597216084608[194] = 0.0;
   out_3968792597216084608[195] = 0.0;
   out_3968792597216084608[196] = 0.0;
   out_3968792597216084608[197] = 0.0;
   out_3968792597216084608[198] = 0.0;
   out_3968792597216084608[199] = 0.0;
   out_3968792597216084608[200] = 0.0;
   out_3968792597216084608[201] = 0.0;
   out_3968792597216084608[202] = 0.0;
   out_3968792597216084608[203] = 0.0;
   out_3968792597216084608[204] = 0.0;
   out_3968792597216084608[205] = 0.0;
   out_3968792597216084608[206] = 0.0;
   out_3968792597216084608[207] = 0.0;
   out_3968792597216084608[208] = 0.0;
   out_3968792597216084608[209] = 1.0;
   out_3968792597216084608[210] = 0.0;
   out_3968792597216084608[211] = 0.0;
   out_3968792597216084608[212] = 0.0;
   out_3968792597216084608[213] = 0.0;
   out_3968792597216084608[214] = 0.0;
   out_3968792597216084608[215] = 0.0;
   out_3968792597216084608[216] = 0.0;
   out_3968792597216084608[217] = 0.0;
   out_3968792597216084608[218] = 0.0;
   out_3968792597216084608[219] = 0.0;
   out_3968792597216084608[220] = 0.0;
   out_3968792597216084608[221] = 0.0;
   out_3968792597216084608[222] = 0.0;
   out_3968792597216084608[223] = 0.0;
   out_3968792597216084608[224] = 0.0;
   out_3968792597216084608[225] = 0.0;
   out_3968792597216084608[226] = 0.0;
   out_3968792597216084608[227] = 0.0;
   out_3968792597216084608[228] = 1.0;
   out_3968792597216084608[229] = 0.0;
   out_3968792597216084608[230] = 0.0;
   out_3968792597216084608[231] = 0.0;
   out_3968792597216084608[232] = 0.0;
   out_3968792597216084608[233] = 0.0;
   out_3968792597216084608[234] = 0.0;
   out_3968792597216084608[235] = 0.0;
   out_3968792597216084608[236] = 0.0;
   out_3968792597216084608[237] = 0.0;
   out_3968792597216084608[238] = 0.0;
   out_3968792597216084608[239] = 0.0;
   out_3968792597216084608[240] = 0.0;
   out_3968792597216084608[241] = 0.0;
   out_3968792597216084608[242] = 0.0;
   out_3968792597216084608[243] = 0.0;
   out_3968792597216084608[244] = 0.0;
   out_3968792597216084608[245] = 0.0;
   out_3968792597216084608[246] = 0.0;
   out_3968792597216084608[247] = 1.0;
   out_3968792597216084608[248] = 0.0;
   out_3968792597216084608[249] = 0.0;
   out_3968792597216084608[250] = 0.0;
   out_3968792597216084608[251] = 0.0;
   out_3968792597216084608[252] = 0.0;
   out_3968792597216084608[253] = 0.0;
   out_3968792597216084608[254] = 0.0;
   out_3968792597216084608[255] = 0.0;
   out_3968792597216084608[256] = 0.0;
   out_3968792597216084608[257] = 0.0;
   out_3968792597216084608[258] = 0.0;
   out_3968792597216084608[259] = 0.0;
   out_3968792597216084608[260] = 0.0;
   out_3968792597216084608[261] = 0.0;
   out_3968792597216084608[262] = 0.0;
   out_3968792597216084608[263] = 0.0;
   out_3968792597216084608[264] = 0.0;
   out_3968792597216084608[265] = 0.0;
   out_3968792597216084608[266] = 1.0;
   out_3968792597216084608[267] = 0.0;
   out_3968792597216084608[268] = 0.0;
   out_3968792597216084608[269] = 0.0;
   out_3968792597216084608[270] = 0.0;
   out_3968792597216084608[271] = 0.0;
   out_3968792597216084608[272] = 0.0;
   out_3968792597216084608[273] = 0.0;
   out_3968792597216084608[274] = 0.0;
   out_3968792597216084608[275] = 0.0;
   out_3968792597216084608[276] = 0.0;
   out_3968792597216084608[277] = 0.0;
   out_3968792597216084608[278] = 0.0;
   out_3968792597216084608[279] = 0.0;
   out_3968792597216084608[280] = 0.0;
   out_3968792597216084608[281] = 0.0;
   out_3968792597216084608[282] = 0.0;
   out_3968792597216084608[283] = 0.0;
   out_3968792597216084608[284] = 0.0;
   out_3968792597216084608[285] = 1.0;
   out_3968792597216084608[286] = 0.0;
   out_3968792597216084608[287] = 0.0;
   out_3968792597216084608[288] = 0.0;
   out_3968792597216084608[289] = 0.0;
   out_3968792597216084608[290] = 0.0;
   out_3968792597216084608[291] = 0.0;
   out_3968792597216084608[292] = 0.0;
   out_3968792597216084608[293] = 0.0;
   out_3968792597216084608[294] = 0.0;
   out_3968792597216084608[295] = 0.0;
   out_3968792597216084608[296] = 0.0;
   out_3968792597216084608[297] = 0.0;
   out_3968792597216084608[298] = 0.0;
   out_3968792597216084608[299] = 0.0;
   out_3968792597216084608[300] = 0.0;
   out_3968792597216084608[301] = 0.0;
   out_3968792597216084608[302] = 0.0;
   out_3968792597216084608[303] = 0.0;
   out_3968792597216084608[304] = 1.0;
   out_3968792597216084608[305] = 0.0;
   out_3968792597216084608[306] = 0.0;
   out_3968792597216084608[307] = 0.0;
   out_3968792597216084608[308] = 0.0;
   out_3968792597216084608[309] = 0.0;
   out_3968792597216084608[310] = 0.0;
   out_3968792597216084608[311] = 0.0;
   out_3968792597216084608[312] = 0.0;
   out_3968792597216084608[313] = 0.0;
   out_3968792597216084608[314] = 0.0;
   out_3968792597216084608[315] = 0.0;
   out_3968792597216084608[316] = 0.0;
   out_3968792597216084608[317] = 0.0;
   out_3968792597216084608[318] = 0.0;
   out_3968792597216084608[319] = 0.0;
   out_3968792597216084608[320] = 0.0;
   out_3968792597216084608[321] = 0.0;
   out_3968792597216084608[322] = 0.0;
   out_3968792597216084608[323] = 1.0;
}
void f_fun(double *state, double dt, double *out_7044522061089307994) {
   out_7044522061089307994[0] = atan2((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), -(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]));
   out_7044522061089307994[1] = asin(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]));
   out_7044522061089307994[2] = atan2(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), -(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]));
   out_7044522061089307994[3] = dt*state[12] + state[3];
   out_7044522061089307994[4] = dt*state[13] + state[4];
   out_7044522061089307994[5] = dt*state[14] + state[5];
   out_7044522061089307994[6] = state[6];
   out_7044522061089307994[7] = state[7];
   out_7044522061089307994[8] = state[8];
   out_7044522061089307994[9] = state[9];
   out_7044522061089307994[10] = state[10];
   out_7044522061089307994[11] = state[11];
   out_7044522061089307994[12] = state[12];
   out_7044522061089307994[13] = state[13];
   out_7044522061089307994[14] = state[14];
   out_7044522061089307994[15] = state[15];
   out_7044522061089307994[16] = state[16];
   out_7044522061089307994[17] = state[17];
}
void F_fun(double *state, double dt, double *out_3356707536384389222) {
   out_3356707536384389222[0] = ((-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*cos(state[0])*cos(state[1]) - sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*cos(state[0])*cos(state[1]) - sin(dt*state[6])*sin(state[0])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_3356707536384389222[1] = ((-sin(dt*state[6])*sin(dt*state[8]) - sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*cos(state[1]) - (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*sin(state[1]) - sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(state[0]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*sin(state[1]) + (-sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) + sin(dt*state[8])*cos(dt*state[6]))*cos(state[1]) - sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(state[0]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_3356707536384389222[2] = 0;
   out_3356707536384389222[3] = 0;
   out_3356707536384389222[4] = 0;
   out_3356707536384389222[5] = 0;
   out_3356707536384389222[6] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(dt*cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) - dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_3356707536384389222[7] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*sin(dt*state[7])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[6])*sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) - dt*sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[7])*cos(dt*state[6])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[8])*sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]) - dt*sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_3356707536384389222[8] = ((dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((dt*sin(dt*state[6])*sin(dt*state[8]) + dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_3356707536384389222[9] = 0;
   out_3356707536384389222[10] = 0;
   out_3356707536384389222[11] = 0;
   out_3356707536384389222[12] = 0;
   out_3356707536384389222[13] = 0;
   out_3356707536384389222[14] = 0;
   out_3356707536384389222[15] = 0;
   out_3356707536384389222[16] = 0;
   out_3356707536384389222[17] = 0;
   out_3356707536384389222[18] = (-sin(dt*state[7])*sin(state[0])*cos(state[1]) - sin(dt*state[8])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_3356707536384389222[19] = (-sin(dt*state[7])*sin(state[1])*cos(state[0]) + sin(dt*state[8])*sin(state[0])*sin(state[1])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_3356707536384389222[20] = 0;
   out_3356707536384389222[21] = 0;
   out_3356707536384389222[22] = 0;
   out_3356707536384389222[23] = 0;
   out_3356707536384389222[24] = 0;
   out_3356707536384389222[25] = (dt*sin(dt*state[7])*sin(dt*state[8])*sin(state[0])*cos(state[1]) - dt*sin(dt*state[7])*sin(state[1])*cos(dt*state[8]) + dt*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_3356707536384389222[26] = (-dt*sin(dt*state[8])*sin(state[1])*cos(dt*state[7]) - dt*sin(state[0])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_3356707536384389222[27] = 0;
   out_3356707536384389222[28] = 0;
   out_3356707536384389222[29] = 0;
   out_3356707536384389222[30] = 0;
   out_3356707536384389222[31] = 0;
   out_3356707536384389222[32] = 0;
   out_3356707536384389222[33] = 0;
   out_3356707536384389222[34] = 0;
   out_3356707536384389222[35] = 0;
   out_3356707536384389222[36] = ((sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_3356707536384389222[37] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-sin(dt*state[7])*sin(state[2])*cos(state[0])*cos(state[1]) + sin(dt*state[8])*sin(state[0])*sin(state[2])*cos(dt*state[7])*cos(state[1]) - sin(state[1])*sin(state[2])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(-sin(dt*state[7])*cos(state[0])*cos(state[1])*cos(state[2]) + sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1])*cos(state[2]) - sin(state[1])*cos(dt*state[7])*cos(dt*state[8])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_3356707536384389222[38] = ((-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (-sin(state[0])*sin(state[1])*sin(state[2]) - cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_3356707536384389222[39] = 0;
   out_3356707536384389222[40] = 0;
   out_3356707536384389222[41] = 0;
   out_3356707536384389222[42] = 0;
   out_3356707536384389222[43] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(dt*(sin(state[0])*cos(state[2]) - sin(state[1])*sin(state[2])*cos(state[0]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*sin(state[2])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(dt*(-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_3356707536384389222[44] = (dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*sin(state[2])*cos(dt*state[7])*cos(state[1]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + (dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[7])*cos(state[1])*cos(state[2]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_3356707536384389222[45] = 0;
   out_3356707536384389222[46] = 0;
   out_3356707536384389222[47] = 0;
   out_3356707536384389222[48] = 0;
   out_3356707536384389222[49] = 0;
   out_3356707536384389222[50] = 0;
   out_3356707536384389222[51] = 0;
   out_3356707536384389222[52] = 0;
   out_3356707536384389222[53] = 0;
   out_3356707536384389222[54] = 0;
   out_3356707536384389222[55] = 0;
   out_3356707536384389222[56] = 0;
   out_3356707536384389222[57] = 1;
   out_3356707536384389222[58] = 0;
   out_3356707536384389222[59] = 0;
   out_3356707536384389222[60] = 0;
   out_3356707536384389222[61] = 0;
   out_3356707536384389222[62] = 0;
   out_3356707536384389222[63] = 0;
   out_3356707536384389222[64] = 0;
   out_3356707536384389222[65] = 0;
   out_3356707536384389222[66] = dt;
   out_3356707536384389222[67] = 0;
   out_3356707536384389222[68] = 0;
   out_3356707536384389222[69] = 0;
   out_3356707536384389222[70] = 0;
   out_3356707536384389222[71] = 0;
   out_3356707536384389222[72] = 0;
   out_3356707536384389222[73] = 0;
   out_3356707536384389222[74] = 0;
   out_3356707536384389222[75] = 0;
   out_3356707536384389222[76] = 1;
   out_3356707536384389222[77] = 0;
   out_3356707536384389222[78] = 0;
   out_3356707536384389222[79] = 0;
   out_3356707536384389222[80] = 0;
   out_3356707536384389222[81] = 0;
   out_3356707536384389222[82] = 0;
   out_3356707536384389222[83] = 0;
   out_3356707536384389222[84] = 0;
   out_3356707536384389222[85] = dt;
   out_3356707536384389222[86] = 0;
   out_3356707536384389222[87] = 0;
   out_3356707536384389222[88] = 0;
   out_3356707536384389222[89] = 0;
   out_3356707536384389222[90] = 0;
   out_3356707536384389222[91] = 0;
   out_3356707536384389222[92] = 0;
   out_3356707536384389222[93] = 0;
   out_3356707536384389222[94] = 0;
   out_3356707536384389222[95] = 1;
   out_3356707536384389222[96] = 0;
   out_3356707536384389222[97] = 0;
   out_3356707536384389222[98] = 0;
   out_3356707536384389222[99] = 0;
   out_3356707536384389222[100] = 0;
   out_3356707536384389222[101] = 0;
   out_3356707536384389222[102] = 0;
   out_3356707536384389222[103] = 0;
   out_3356707536384389222[104] = dt;
   out_3356707536384389222[105] = 0;
   out_3356707536384389222[106] = 0;
   out_3356707536384389222[107] = 0;
   out_3356707536384389222[108] = 0;
   out_3356707536384389222[109] = 0;
   out_3356707536384389222[110] = 0;
   out_3356707536384389222[111] = 0;
   out_3356707536384389222[112] = 0;
   out_3356707536384389222[113] = 0;
   out_3356707536384389222[114] = 1;
   out_3356707536384389222[115] = 0;
   out_3356707536384389222[116] = 0;
   out_3356707536384389222[117] = 0;
   out_3356707536384389222[118] = 0;
   out_3356707536384389222[119] = 0;
   out_3356707536384389222[120] = 0;
   out_3356707536384389222[121] = 0;
   out_3356707536384389222[122] = 0;
   out_3356707536384389222[123] = 0;
   out_3356707536384389222[124] = 0;
   out_3356707536384389222[125] = 0;
   out_3356707536384389222[126] = 0;
   out_3356707536384389222[127] = 0;
   out_3356707536384389222[128] = 0;
   out_3356707536384389222[129] = 0;
   out_3356707536384389222[130] = 0;
   out_3356707536384389222[131] = 0;
   out_3356707536384389222[132] = 0;
   out_3356707536384389222[133] = 1;
   out_3356707536384389222[134] = 0;
   out_3356707536384389222[135] = 0;
   out_3356707536384389222[136] = 0;
   out_3356707536384389222[137] = 0;
   out_3356707536384389222[138] = 0;
   out_3356707536384389222[139] = 0;
   out_3356707536384389222[140] = 0;
   out_3356707536384389222[141] = 0;
   out_3356707536384389222[142] = 0;
   out_3356707536384389222[143] = 0;
   out_3356707536384389222[144] = 0;
   out_3356707536384389222[145] = 0;
   out_3356707536384389222[146] = 0;
   out_3356707536384389222[147] = 0;
   out_3356707536384389222[148] = 0;
   out_3356707536384389222[149] = 0;
   out_3356707536384389222[150] = 0;
   out_3356707536384389222[151] = 0;
   out_3356707536384389222[152] = 1;
   out_3356707536384389222[153] = 0;
   out_3356707536384389222[154] = 0;
   out_3356707536384389222[155] = 0;
   out_3356707536384389222[156] = 0;
   out_3356707536384389222[157] = 0;
   out_3356707536384389222[158] = 0;
   out_3356707536384389222[159] = 0;
   out_3356707536384389222[160] = 0;
   out_3356707536384389222[161] = 0;
   out_3356707536384389222[162] = 0;
   out_3356707536384389222[163] = 0;
   out_3356707536384389222[164] = 0;
   out_3356707536384389222[165] = 0;
   out_3356707536384389222[166] = 0;
   out_3356707536384389222[167] = 0;
   out_3356707536384389222[168] = 0;
   out_3356707536384389222[169] = 0;
   out_3356707536384389222[170] = 0;
   out_3356707536384389222[171] = 1;
   out_3356707536384389222[172] = 0;
   out_3356707536384389222[173] = 0;
   out_3356707536384389222[174] = 0;
   out_3356707536384389222[175] = 0;
   out_3356707536384389222[176] = 0;
   out_3356707536384389222[177] = 0;
   out_3356707536384389222[178] = 0;
   out_3356707536384389222[179] = 0;
   out_3356707536384389222[180] = 0;
   out_3356707536384389222[181] = 0;
   out_3356707536384389222[182] = 0;
   out_3356707536384389222[183] = 0;
   out_3356707536384389222[184] = 0;
   out_3356707536384389222[185] = 0;
   out_3356707536384389222[186] = 0;
   out_3356707536384389222[187] = 0;
   out_3356707536384389222[188] = 0;
   out_3356707536384389222[189] = 0;
   out_3356707536384389222[190] = 1;
   out_3356707536384389222[191] = 0;
   out_3356707536384389222[192] = 0;
   out_3356707536384389222[193] = 0;
   out_3356707536384389222[194] = 0;
   out_3356707536384389222[195] = 0;
   out_3356707536384389222[196] = 0;
   out_3356707536384389222[197] = 0;
   out_3356707536384389222[198] = 0;
   out_3356707536384389222[199] = 0;
   out_3356707536384389222[200] = 0;
   out_3356707536384389222[201] = 0;
   out_3356707536384389222[202] = 0;
   out_3356707536384389222[203] = 0;
   out_3356707536384389222[204] = 0;
   out_3356707536384389222[205] = 0;
   out_3356707536384389222[206] = 0;
   out_3356707536384389222[207] = 0;
   out_3356707536384389222[208] = 0;
   out_3356707536384389222[209] = 1;
   out_3356707536384389222[210] = 0;
   out_3356707536384389222[211] = 0;
   out_3356707536384389222[212] = 0;
   out_3356707536384389222[213] = 0;
   out_3356707536384389222[214] = 0;
   out_3356707536384389222[215] = 0;
   out_3356707536384389222[216] = 0;
   out_3356707536384389222[217] = 0;
   out_3356707536384389222[218] = 0;
   out_3356707536384389222[219] = 0;
   out_3356707536384389222[220] = 0;
   out_3356707536384389222[221] = 0;
   out_3356707536384389222[222] = 0;
   out_3356707536384389222[223] = 0;
   out_3356707536384389222[224] = 0;
   out_3356707536384389222[225] = 0;
   out_3356707536384389222[226] = 0;
   out_3356707536384389222[227] = 0;
   out_3356707536384389222[228] = 1;
   out_3356707536384389222[229] = 0;
   out_3356707536384389222[230] = 0;
   out_3356707536384389222[231] = 0;
   out_3356707536384389222[232] = 0;
   out_3356707536384389222[233] = 0;
   out_3356707536384389222[234] = 0;
   out_3356707536384389222[235] = 0;
   out_3356707536384389222[236] = 0;
   out_3356707536384389222[237] = 0;
   out_3356707536384389222[238] = 0;
   out_3356707536384389222[239] = 0;
   out_3356707536384389222[240] = 0;
   out_3356707536384389222[241] = 0;
   out_3356707536384389222[242] = 0;
   out_3356707536384389222[243] = 0;
   out_3356707536384389222[244] = 0;
   out_3356707536384389222[245] = 0;
   out_3356707536384389222[246] = 0;
   out_3356707536384389222[247] = 1;
   out_3356707536384389222[248] = 0;
   out_3356707536384389222[249] = 0;
   out_3356707536384389222[250] = 0;
   out_3356707536384389222[251] = 0;
   out_3356707536384389222[252] = 0;
   out_3356707536384389222[253] = 0;
   out_3356707536384389222[254] = 0;
   out_3356707536384389222[255] = 0;
   out_3356707536384389222[256] = 0;
   out_3356707536384389222[257] = 0;
   out_3356707536384389222[258] = 0;
   out_3356707536384389222[259] = 0;
   out_3356707536384389222[260] = 0;
   out_3356707536384389222[261] = 0;
   out_3356707536384389222[262] = 0;
   out_3356707536384389222[263] = 0;
   out_3356707536384389222[264] = 0;
   out_3356707536384389222[265] = 0;
   out_3356707536384389222[266] = 1;
   out_3356707536384389222[267] = 0;
   out_3356707536384389222[268] = 0;
   out_3356707536384389222[269] = 0;
   out_3356707536384389222[270] = 0;
   out_3356707536384389222[271] = 0;
   out_3356707536384389222[272] = 0;
   out_3356707536384389222[273] = 0;
   out_3356707536384389222[274] = 0;
   out_3356707536384389222[275] = 0;
   out_3356707536384389222[276] = 0;
   out_3356707536384389222[277] = 0;
   out_3356707536384389222[278] = 0;
   out_3356707536384389222[279] = 0;
   out_3356707536384389222[280] = 0;
   out_3356707536384389222[281] = 0;
   out_3356707536384389222[282] = 0;
   out_3356707536384389222[283] = 0;
   out_3356707536384389222[284] = 0;
   out_3356707536384389222[285] = 1;
   out_3356707536384389222[286] = 0;
   out_3356707536384389222[287] = 0;
   out_3356707536384389222[288] = 0;
   out_3356707536384389222[289] = 0;
   out_3356707536384389222[290] = 0;
   out_3356707536384389222[291] = 0;
   out_3356707536384389222[292] = 0;
   out_3356707536384389222[293] = 0;
   out_3356707536384389222[294] = 0;
   out_3356707536384389222[295] = 0;
   out_3356707536384389222[296] = 0;
   out_3356707536384389222[297] = 0;
   out_3356707536384389222[298] = 0;
   out_3356707536384389222[299] = 0;
   out_3356707536384389222[300] = 0;
   out_3356707536384389222[301] = 0;
   out_3356707536384389222[302] = 0;
   out_3356707536384389222[303] = 0;
   out_3356707536384389222[304] = 1;
   out_3356707536384389222[305] = 0;
   out_3356707536384389222[306] = 0;
   out_3356707536384389222[307] = 0;
   out_3356707536384389222[308] = 0;
   out_3356707536384389222[309] = 0;
   out_3356707536384389222[310] = 0;
   out_3356707536384389222[311] = 0;
   out_3356707536384389222[312] = 0;
   out_3356707536384389222[313] = 0;
   out_3356707536384389222[314] = 0;
   out_3356707536384389222[315] = 0;
   out_3356707536384389222[316] = 0;
   out_3356707536384389222[317] = 0;
   out_3356707536384389222[318] = 0;
   out_3356707536384389222[319] = 0;
   out_3356707536384389222[320] = 0;
   out_3356707536384389222[321] = 0;
   out_3356707536384389222[322] = 0;
   out_3356707536384389222[323] = 1;
}
void h_4(double *state, double *unused, double *out_1709927411175807614) {
   out_1709927411175807614[0] = state[6] + state[9];
   out_1709927411175807614[1] = state[7] + state[10];
   out_1709927411175807614[2] = state[8] + state[11];
}
void H_4(double *state, double *unused, double *out_2913280046878528883) {
   out_2913280046878528883[0] = 0;
   out_2913280046878528883[1] = 0;
   out_2913280046878528883[2] = 0;
   out_2913280046878528883[3] = 0;
   out_2913280046878528883[4] = 0;
   out_2913280046878528883[5] = 0;
   out_2913280046878528883[6] = 1;
   out_2913280046878528883[7] = 0;
   out_2913280046878528883[8] = 0;
   out_2913280046878528883[9] = 1;
   out_2913280046878528883[10] = 0;
   out_2913280046878528883[11] = 0;
   out_2913280046878528883[12] = 0;
   out_2913280046878528883[13] = 0;
   out_2913280046878528883[14] = 0;
   out_2913280046878528883[15] = 0;
   out_2913280046878528883[16] = 0;
   out_2913280046878528883[17] = 0;
   out_2913280046878528883[18] = 0;
   out_2913280046878528883[19] = 0;
   out_2913280046878528883[20] = 0;
   out_2913280046878528883[21] = 0;
   out_2913280046878528883[22] = 0;
   out_2913280046878528883[23] = 0;
   out_2913280046878528883[24] = 0;
   out_2913280046878528883[25] = 1;
   out_2913280046878528883[26] = 0;
   out_2913280046878528883[27] = 0;
   out_2913280046878528883[28] = 1;
   out_2913280046878528883[29] = 0;
   out_2913280046878528883[30] = 0;
   out_2913280046878528883[31] = 0;
   out_2913280046878528883[32] = 0;
   out_2913280046878528883[33] = 0;
   out_2913280046878528883[34] = 0;
   out_2913280046878528883[35] = 0;
   out_2913280046878528883[36] = 0;
   out_2913280046878528883[37] = 0;
   out_2913280046878528883[38] = 0;
   out_2913280046878528883[39] = 0;
   out_2913280046878528883[40] = 0;
   out_2913280046878528883[41] = 0;
   out_2913280046878528883[42] = 0;
   out_2913280046878528883[43] = 0;
   out_2913280046878528883[44] = 1;
   out_2913280046878528883[45] = 0;
   out_2913280046878528883[46] = 0;
   out_2913280046878528883[47] = 1;
   out_2913280046878528883[48] = 0;
   out_2913280046878528883[49] = 0;
   out_2913280046878528883[50] = 0;
   out_2913280046878528883[51] = 0;
   out_2913280046878528883[52] = 0;
   out_2913280046878528883[53] = 0;
}
void h_10(double *state, double *unused, double *out_16409649234438524) {
   out_16409649234438524[0] = 9.8100000000000005*sin(state[1]) - state[4]*state[8] + state[5]*state[7] + state[12] + state[15];
   out_16409649234438524[1] = -9.8100000000000005*sin(state[0])*cos(state[1]) + state[3]*state[8] - state[5]*state[6] + state[13] + state[16];
   out_16409649234438524[2] = -9.8100000000000005*cos(state[0])*cos(state[1]) - state[3]*state[7] + state[4]*state[6] + state[14] + state[17];
}
void H_10(double *state, double *unused, double *out_6885326890608187859) {
   out_6885326890608187859[0] = 0;
   out_6885326890608187859[1] = 9.8100000000000005*cos(state[1]);
   out_6885326890608187859[2] = 0;
   out_6885326890608187859[3] = 0;
   out_6885326890608187859[4] = -state[8];
   out_6885326890608187859[5] = state[7];
   out_6885326890608187859[6] = 0;
   out_6885326890608187859[7] = state[5];
   out_6885326890608187859[8] = -state[4];
   out_6885326890608187859[9] = 0;
   out_6885326890608187859[10] = 0;
   out_6885326890608187859[11] = 0;
   out_6885326890608187859[12] = 1;
   out_6885326890608187859[13] = 0;
   out_6885326890608187859[14] = 0;
   out_6885326890608187859[15] = 1;
   out_6885326890608187859[16] = 0;
   out_6885326890608187859[17] = 0;
   out_6885326890608187859[18] = -9.8100000000000005*cos(state[0])*cos(state[1]);
   out_6885326890608187859[19] = 9.8100000000000005*sin(state[0])*sin(state[1]);
   out_6885326890608187859[20] = 0;
   out_6885326890608187859[21] = state[8];
   out_6885326890608187859[22] = 0;
   out_6885326890608187859[23] = -state[6];
   out_6885326890608187859[24] = -state[5];
   out_6885326890608187859[25] = 0;
   out_6885326890608187859[26] = state[3];
   out_6885326890608187859[27] = 0;
   out_6885326890608187859[28] = 0;
   out_6885326890608187859[29] = 0;
   out_6885326890608187859[30] = 0;
   out_6885326890608187859[31] = 1;
   out_6885326890608187859[32] = 0;
   out_6885326890608187859[33] = 0;
   out_6885326890608187859[34] = 1;
   out_6885326890608187859[35] = 0;
   out_6885326890608187859[36] = 9.8100000000000005*sin(state[0])*cos(state[1]);
   out_6885326890608187859[37] = 9.8100000000000005*sin(state[1])*cos(state[0]);
   out_6885326890608187859[38] = 0;
   out_6885326890608187859[39] = -state[7];
   out_6885326890608187859[40] = state[6];
   out_6885326890608187859[41] = 0;
   out_6885326890608187859[42] = state[4];
   out_6885326890608187859[43] = -state[3];
   out_6885326890608187859[44] = 0;
   out_6885326890608187859[45] = 0;
   out_6885326890608187859[46] = 0;
   out_6885326890608187859[47] = 0;
   out_6885326890608187859[48] = 0;
   out_6885326890608187859[49] = 0;
   out_6885326890608187859[50] = 1;
   out_6885326890608187859[51] = 0;
   out_6885326890608187859[52] = 0;
   out_6885326890608187859[53] = 1;
}
void h_13(double *state, double *unused, double *out_4669164287101945031) {
   out_4669164287101945031[0] = state[3];
   out_4669164287101945031[1] = state[4];
   out_4669164287101945031[2] = state[5];
}
void H_13(double *state, double *unused, double *out_6125553872210861684) {
   out_6125553872210861684[0] = 0;
   out_6125553872210861684[1] = 0;
   out_6125553872210861684[2] = 0;
   out_6125553872210861684[3] = 1;
   out_6125553872210861684[4] = 0;
   out_6125553872210861684[5] = 0;
   out_6125553872210861684[6] = 0;
   out_6125553872210861684[7] = 0;
   out_6125553872210861684[8] = 0;
   out_6125553872210861684[9] = 0;
   out_6125553872210861684[10] = 0;
   out_6125553872210861684[11] = 0;
   out_6125553872210861684[12] = 0;
   out_6125553872210861684[13] = 0;
   out_6125553872210861684[14] = 0;
   out_6125553872210861684[15] = 0;
   out_6125553872210861684[16] = 0;
   out_6125553872210861684[17] = 0;
   out_6125553872210861684[18] = 0;
   out_6125553872210861684[19] = 0;
   out_6125553872210861684[20] = 0;
   out_6125553872210861684[21] = 0;
   out_6125553872210861684[22] = 1;
   out_6125553872210861684[23] = 0;
   out_6125553872210861684[24] = 0;
   out_6125553872210861684[25] = 0;
   out_6125553872210861684[26] = 0;
   out_6125553872210861684[27] = 0;
   out_6125553872210861684[28] = 0;
   out_6125553872210861684[29] = 0;
   out_6125553872210861684[30] = 0;
   out_6125553872210861684[31] = 0;
   out_6125553872210861684[32] = 0;
   out_6125553872210861684[33] = 0;
   out_6125553872210861684[34] = 0;
   out_6125553872210861684[35] = 0;
   out_6125553872210861684[36] = 0;
   out_6125553872210861684[37] = 0;
   out_6125553872210861684[38] = 0;
   out_6125553872210861684[39] = 0;
   out_6125553872210861684[40] = 0;
   out_6125553872210861684[41] = 1;
   out_6125553872210861684[42] = 0;
   out_6125553872210861684[43] = 0;
   out_6125553872210861684[44] = 0;
   out_6125553872210861684[45] = 0;
   out_6125553872210861684[46] = 0;
   out_6125553872210861684[47] = 0;
   out_6125553872210861684[48] = 0;
   out_6125553872210861684[49] = 0;
   out_6125553872210861684[50] = 0;
   out_6125553872210861684[51] = 0;
   out_6125553872210861684[52] = 0;
   out_6125553872210861684[53] = 0;
}
void h_14(double *state, double *unused, double *out_2959380713717347066) {
   out_2959380713717347066[0] = state[6];
   out_2959380713717347066[1] = state[7];
   out_2959380713717347066[2] = state[8];
}
void H_14(double *state, double *unused, double *out_6876520903218013412) {
   out_6876520903218013412[0] = 0;
   out_6876520903218013412[1] = 0;
   out_6876520903218013412[2] = 0;
   out_6876520903218013412[3] = 0;
   out_6876520903218013412[4] = 0;
   out_6876520903218013412[5] = 0;
   out_6876520903218013412[6] = 1;
   out_6876520903218013412[7] = 0;
   out_6876520903218013412[8] = 0;
   out_6876520903218013412[9] = 0;
   out_6876520903218013412[10] = 0;
   out_6876520903218013412[11] = 0;
   out_6876520903218013412[12] = 0;
   out_6876520903218013412[13] = 0;
   out_6876520903218013412[14] = 0;
   out_6876520903218013412[15] = 0;
   out_6876520903218013412[16] = 0;
   out_6876520903218013412[17] = 0;
   out_6876520903218013412[18] = 0;
   out_6876520903218013412[19] = 0;
   out_6876520903218013412[20] = 0;
   out_6876520903218013412[21] = 0;
   out_6876520903218013412[22] = 0;
   out_6876520903218013412[23] = 0;
   out_6876520903218013412[24] = 0;
   out_6876520903218013412[25] = 1;
   out_6876520903218013412[26] = 0;
   out_6876520903218013412[27] = 0;
   out_6876520903218013412[28] = 0;
   out_6876520903218013412[29] = 0;
   out_6876520903218013412[30] = 0;
   out_6876520903218013412[31] = 0;
   out_6876520903218013412[32] = 0;
   out_6876520903218013412[33] = 0;
   out_6876520903218013412[34] = 0;
   out_6876520903218013412[35] = 0;
   out_6876520903218013412[36] = 0;
   out_6876520903218013412[37] = 0;
   out_6876520903218013412[38] = 0;
   out_6876520903218013412[39] = 0;
   out_6876520903218013412[40] = 0;
   out_6876520903218013412[41] = 0;
   out_6876520903218013412[42] = 0;
   out_6876520903218013412[43] = 0;
   out_6876520903218013412[44] = 1;
   out_6876520903218013412[45] = 0;
   out_6876520903218013412[46] = 0;
   out_6876520903218013412[47] = 0;
   out_6876520903218013412[48] = 0;
   out_6876520903218013412[49] = 0;
   out_6876520903218013412[50] = 0;
   out_6876520903218013412[51] = 0;
   out_6876520903218013412[52] = 0;
   out_6876520903218013412[53] = 0;
}
#include <eigen3/Eigen/Dense>
#include <iostream>

typedef Eigen::Matrix<double, DIM, DIM, Eigen::RowMajor> DDM;
typedef Eigen::Matrix<double, EDIM, EDIM, Eigen::RowMajor> EEM;
typedef Eigen::Matrix<double, DIM, EDIM, Eigen::RowMajor> DEM;

void predict(double *in_x, double *in_P, double *in_Q, double dt) {
  typedef Eigen::Matrix<double, MEDIM, MEDIM, Eigen::RowMajor> RRM;

  double nx[DIM] = {0};
  double in_F[EDIM*EDIM] = {0};

  // functions from sympy
  f_fun(in_x, dt, nx);
  F_fun(in_x, dt, in_F);


  EEM F(in_F);
  EEM P(in_P);
  EEM Q(in_Q);

  RRM F_main = F.topLeftCorner(MEDIM, MEDIM);
  P.topLeftCorner(MEDIM, MEDIM) = (F_main * P.topLeftCorner(MEDIM, MEDIM)) * F_main.transpose();
  P.topRightCorner(MEDIM, EDIM - MEDIM) = F_main * P.topRightCorner(MEDIM, EDIM - MEDIM);
  P.bottomLeftCorner(EDIM - MEDIM, MEDIM) = P.bottomLeftCorner(EDIM - MEDIM, MEDIM) * F_main.transpose();

  P = P + dt*Q;

  // copy out state
  memcpy(in_x, nx, DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
}

// note: extra_args dim only correct when null space projecting
// otherwise 1
template <int ZDIM, int EADIM, bool MAHA_TEST>
void update(double *in_x, double *in_P, Hfun h_fun, Hfun H_fun, Hfun Hea_fun, double *in_z, double *in_R, double *in_ea, double MAHA_THRESHOLD) {
  typedef Eigen::Matrix<double, ZDIM, ZDIM, Eigen::RowMajor> ZZM;
  typedef Eigen::Matrix<double, ZDIM, DIM, Eigen::RowMajor> ZDM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, EDIM, Eigen::RowMajor> XEM;
  //typedef Eigen::Matrix<double, EDIM, ZDIM, Eigen::RowMajor> EZM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, 1> X1M;
  typedef Eigen::Matrix<double, Eigen::Dynamic, Eigen::Dynamic, Eigen::RowMajor> XXM;

  double in_hx[ZDIM] = {0};
  double in_H[ZDIM * DIM] = {0};
  double in_H_mod[EDIM * DIM] = {0};
  double delta_x[EDIM] = {0};
  double x_new[DIM] = {0};


  // state x, P
  Eigen::Matrix<double, ZDIM, 1> z(in_z);
  EEM P(in_P);
  ZZM pre_R(in_R);

  // functions from sympy
  h_fun(in_x, in_ea, in_hx);
  H_fun(in_x, in_ea, in_H);
  ZDM pre_H(in_H);

  // get y (y = z - hx)
  Eigen::Matrix<double, ZDIM, 1> pre_y(in_hx); pre_y = z - pre_y;
  X1M y; XXM H; XXM R;
  if (Hea_fun){
    typedef Eigen::Matrix<double, ZDIM, EADIM, Eigen::RowMajor> ZAM;
    double in_Hea[ZDIM * EADIM] = {0};
    Hea_fun(in_x, in_ea, in_Hea);
    ZAM Hea(in_Hea);
    XXM A = Hea.transpose().fullPivLu().kernel();


    y = A.transpose() * pre_y;
    H = A.transpose() * pre_H;
    R = A.transpose() * pre_R * A;
  } else {
    y = pre_y;
    H = pre_H;
    R = pre_R;
  }
  // get modified H
  H_mod_fun(in_x, in_H_mod);
  DEM H_mod(in_H_mod);
  XEM H_err = H * H_mod;

  // Do mahalobis distance test
  if (MAHA_TEST){
    XXM a = (H_err * P * H_err.transpose() + R).inverse();
    double maha_dist = y.transpose() * a * y;
    if (maha_dist > MAHA_THRESHOLD){
      R = 1.0e16 * R;
    }
  }

  // Outlier resilient weighting
  double weight = 1;//(1.5)/(1 + y.squaredNorm()/R.sum());

  // kalman gains and I_KH
  XXM S = ((H_err * P) * H_err.transpose()) + R/weight;
  XEM KT = S.fullPivLu().solve(H_err * P.transpose());
  //EZM K = KT.transpose(); TODO: WHY DOES THIS NOT COMPILE?
  //EZM K = S.fullPivLu().solve(H_err * P.transpose()).transpose();
  //std::cout << "Here is the matrix rot:\n" << K << std::endl;
  EEM I_KH = Eigen::Matrix<double, EDIM, EDIM>::Identity() - (KT.transpose() * H_err);

  // update state by injecting dx
  Eigen::Matrix<double, EDIM, 1> dx(delta_x);
  dx  = (KT.transpose() * y);
  memcpy(delta_x, dx.data(), EDIM * sizeof(double));
  err_fun(in_x, delta_x, x_new);
  Eigen::Matrix<double, DIM, 1> x(x_new);

  // update cov
  P = ((I_KH * P) * I_KH.transpose()) + ((KT.transpose() * R) * KT);

  // copy out state
  memcpy(in_x, x.data(), DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
  memcpy(in_z, y.data(), y.rows() * sizeof(double));
}




}
extern "C" {

void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_4, H_4, NULL, in_z, in_R, in_ea, MAHA_THRESH_4);
}
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_10, H_10, NULL, in_z, in_R, in_ea, MAHA_THRESH_10);
}
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_13, H_13, NULL, in_z, in_R, in_ea, MAHA_THRESH_13);
}
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_14, H_14, NULL, in_z, in_R, in_ea, MAHA_THRESH_14);
}
void pose_err_fun(double *nom_x, double *delta_x, double *out_7289898243641947259) {
  err_fun(nom_x, delta_x, out_7289898243641947259);
}
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_4916988739356334966) {
  inv_err_fun(nom_x, true_x, out_4916988739356334966);
}
void pose_H_mod_fun(double *state, double *out_3968792597216084608) {
  H_mod_fun(state, out_3968792597216084608);
}
void pose_f_fun(double *state, double dt, double *out_7044522061089307994) {
  f_fun(state,  dt, out_7044522061089307994);
}
void pose_F_fun(double *state, double dt, double *out_3356707536384389222) {
  F_fun(state,  dt, out_3356707536384389222);
}
void pose_h_4(double *state, double *unused, double *out_1709927411175807614) {
  h_4(state, unused, out_1709927411175807614);
}
void pose_H_4(double *state, double *unused, double *out_2913280046878528883) {
  H_4(state, unused, out_2913280046878528883);
}
void pose_h_10(double *state, double *unused, double *out_16409649234438524) {
  h_10(state, unused, out_16409649234438524);
}
void pose_H_10(double *state, double *unused, double *out_6885326890608187859) {
  H_10(state, unused, out_6885326890608187859);
}
void pose_h_13(double *state, double *unused, double *out_4669164287101945031) {
  h_13(state, unused, out_4669164287101945031);
}
void pose_H_13(double *state, double *unused, double *out_6125553872210861684) {
  H_13(state, unused, out_6125553872210861684);
}
void pose_h_14(double *state, double *unused, double *out_2959380713717347066) {
  h_14(state, unused, out_2959380713717347066);
}
void pose_H_14(double *state, double *unused, double *out_6876520903218013412) {
  H_14(state, unused, out_6876520903218013412);
}
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt) {
  predict(in_x, in_P, in_Q, dt);
}
}

const EKF pose = {
  .name = "pose",
  .kinds = { 4, 10, 13, 14 },
  .feature_kinds = {  },
  .f_fun = pose_f_fun,
  .F_fun = pose_F_fun,
  .err_fun = pose_err_fun,
  .inv_err_fun = pose_inv_err_fun,
  .H_mod_fun = pose_H_mod_fun,
  .predict = pose_predict,
  .hs = {
    { 4, pose_h_4 },
    { 10, pose_h_10 },
    { 13, pose_h_13 },
    { 14, pose_h_14 },
  },
  .Hs = {
    { 4, pose_H_4 },
    { 10, pose_H_10 },
    { 13, pose_H_13 },
    { 14, pose_H_14 },
  },
  .updates = {
    { 4, pose_update_4 },
    { 10, pose_update_10 },
    { 13, pose_update_13 },
    { 14, pose_update_14 },
  },
  .Hes = {
  },
  .sets = {
  },
  .extra_routines = {
  },
};

ekf_lib_init(pose)
