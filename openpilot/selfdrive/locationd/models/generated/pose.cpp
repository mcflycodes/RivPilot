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
void err_fun(double *nom_x, double *delta_x, double *out_7709584353197367881) {
   out_7709584353197367881[0] = delta_x[0] + nom_x[0];
   out_7709584353197367881[1] = delta_x[1] + nom_x[1];
   out_7709584353197367881[2] = delta_x[2] + nom_x[2];
   out_7709584353197367881[3] = delta_x[3] + nom_x[3];
   out_7709584353197367881[4] = delta_x[4] + nom_x[4];
   out_7709584353197367881[5] = delta_x[5] + nom_x[5];
   out_7709584353197367881[6] = delta_x[6] + nom_x[6];
   out_7709584353197367881[7] = delta_x[7] + nom_x[7];
   out_7709584353197367881[8] = delta_x[8] + nom_x[8];
   out_7709584353197367881[9] = delta_x[9] + nom_x[9];
   out_7709584353197367881[10] = delta_x[10] + nom_x[10];
   out_7709584353197367881[11] = delta_x[11] + nom_x[11];
   out_7709584353197367881[12] = delta_x[12] + nom_x[12];
   out_7709584353197367881[13] = delta_x[13] + nom_x[13];
   out_7709584353197367881[14] = delta_x[14] + nom_x[14];
   out_7709584353197367881[15] = delta_x[15] + nom_x[15];
   out_7709584353197367881[16] = delta_x[16] + nom_x[16];
   out_7709584353197367881[17] = delta_x[17] + nom_x[17];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_4628944939154242342) {
   out_4628944939154242342[0] = -nom_x[0] + true_x[0];
   out_4628944939154242342[1] = -nom_x[1] + true_x[1];
   out_4628944939154242342[2] = -nom_x[2] + true_x[2];
   out_4628944939154242342[3] = -nom_x[3] + true_x[3];
   out_4628944939154242342[4] = -nom_x[4] + true_x[4];
   out_4628944939154242342[5] = -nom_x[5] + true_x[5];
   out_4628944939154242342[6] = -nom_x[6] + true_x[6];
   out_4628944939154242342[7] = -nom_x[7] + true_x[7];
   out_4628944939154242342[8] = -nom_x[8] + true_x[8];
   out_4628944939154242342[9] = -nom_x[9] + true_x[9];
   out_4628944939154242342[10] = -nom_x[10] + true_x[10];
   out_4628944939154242342[11] = -nom_x[11] + true_x[11];
   out_4628944939154242342[12] = -nom_x[12] + true_x[12];
   out_4628944939154242342[13] = -nom_x[13] + true_x[13];
   out_4628944939154242342[14] = -nom_x[14] + true_x[14];
   out_4628944939154242342[15] = -nom_x[15] + true_x[15];
   out_4628944939154242342[16] = -nom_x[16] + true_x[16];
   out_4628944939154242342[17] = -nom_x[17] + true_x[17];
}
void H_mod_fun(double *state, double *out_6637199455637433957) {
   out_6637199455637433957[0] = 1.0;
   out_6637199455637433957[1] = 0.0;
   out_6637199455637433957[2] = 0.0;
   out_6637199455637433957[3] = 0.0;
   out_6637199455637433957[4] = 0.0;
   out_6637199455637433957[5] = 0.0;
   out_6637199455637433957[6] = 0.0;
   out_6637199455637433957[7] = 0.0;
   out_6637199455637433957[8] = 0.0;
   out_6637199455637433957[9] = 0.0;
   out_6637199455637433957[10] = 0.0;
   out_6637199455637433957[11] = 0.0;
   out_6637199455637433957[12] = 0.0;
   out_6637199455637433957[13] = 0.0;
   out_6637199455637433957[14] = 0.0;
   out_6637199455637433957[15] = 0.0;
   out_6637199455637433957[16] = 0.0;
   out_6637199455637433957[17] = 0.0;
   out_6637199455637433957[18] = 0.0;
   out_6637199455637433957[19] = 1.0;
   out_6637199455637433957[20] = 0.0;
   out_6637199455637433957[21] = 0.0;
   out_6637199455637433957[22] = 0.0;
   out_6637199455637433957[23] = 0.0;
   out_6637199455637433957[24] = 0.0;
   out_6637199455637433957[25] = 0.0;
   out_6637199455637433957[26] = 0.0;
   out_6637199455637433957[27] = 0.0;
   out_6637199455637433957[28] = 0.0;
   out_6637199455637433957[29] = 0.0;
   out_6637199455637433957[30] = 0.0;
   out_6637199455637433957[31] = 0.0;
   out_6637199455637433957[32] = 0.0;
   out_6637199455637433957[33] = 0.0;
   out_6637199455637433957[34] = 0.0;
   out_6637199455637433957[35] = 0.0;
   out_6637199455637433957[36] = 0.0;
   out_6637199455637433957[37] = 0.0;
   out_6637199455637433957[38] = 1.0;
   out_6637199455637433957[39] = 0.0;
   out_6637199455637433957[40] = 0.0;
   out_6637199455637433957[41] = 0.0;
   out_6637199455637433957[42] = 0.0;
   out_6637199455637433957[43] = 0.0;
   out_6637199455637433957[44] = 0.0;
   out_6637199455637433957[45] = 0.0;
   out_6637199455637433957[46] = 0.0;
   out_6637199455637433957[47] = 0.0;
   out_6637199455637433957[48] = 0.0;
   out_6637199455637433957[49] = 0.0;
   out_6637199455637433957[50] = 0.0;
   out_6637199455637433957[51] = 0.0;
   out_6637199455637433957[52] = 0.0;
   out_6637199455637433957[53] = 0.0;
   out_6637199455637433957[54] = 0.0;
   out_6637199455637433957[55] = 0.0;
   out_6637199455637433957[56] = 0.0;
   out_6637199455637433957[57] = 1.0;
   out_6637199455637433957[58] = 0.0;
   out_6637199455637433957[59] = 0.0;
   out_6637199455637433957[60] = 0.0;
   out_6637199455637433957[61] = 0.0;
   out_6637199455637433957[62] = 0.0;
   out_6637199455637433957[63] = 0.0;
   out_6637199455637433957[64] = 0.0;
   out_6637199455637433957[65] = 0.0;
   out_6637199455637433957[66] = 0.0;
   out_6637199455637433957[67] = 0.0;
   out_6637199455637433957[68] = 0.0;
   out_6637199455637433957[69] = 0.0;
   out_6637199455637433957[70] = 0.0;
   out_6637199455637433957[71] = 0.0;
   out_6637199455637433957[72] = 0.0;
   out_6637199455637433957[73] = 0.0;
   out_6637199455637433957[74] = 0.0;
   out_6637199455637433957[75] = 0.0;
   out_6637199455637433957[76] = 1.0;
   out_6637199455637433957[77] = 0.0;
   out_6637199455637433957[78] = 0.0;
   out_6637199455637433957[79] = 0.0;
   out_6637199455637433957[80] = 0.0;
   out_6637199455637433957[81] = 0.0;
   out_6637199455637433957[82] = 0.0;
   out_6637199455637433957[83] = 0.0;
   out_6637199455637433957[84] = 0.0;
   out_6637199455637433957[85] = 0.0;
   out_6637199455637433957[86] = 0.0;
   out_6637199455637433957[87] = 0.0;
   out_6637199455637433957[88] = 0.0;
   out_6637199455637433957[89] = 0.0;
   out_6637199455637433957[90] = 0.0;
   out_6637199455637433957[91] = 0.0;
   out_6637199455637433957[92] = 0.0;
   out_6637199455637433957[93] = 0.0;
   out_6637199455637433957[94] = 0.0;
   out_6637199455637433957[95] = 1.0;
   out_6637199455637433957[96] = 0.0;
   out_6637199455637433957[97] = 0.0;
   out_6637199455637433957[98] = 0.0;
   out_6637199455637433957[99] = 0.0;
   out_6637199455637433957[100] = 0.0;
   out_6637199455637433957[101] = 0.0;
   out_6637199455637433957[102] = 0.0;
   out_6637199455637433957[103] = 0.0;
   out_6637199455637433957[104] = 0.0;
   out_6637199455637433957[105] = 0.0;
   out_6637199455637433957[106] = 0.0;
   out_6637199455637433957[107] = 0.0;
   out_6637199455637433957[108] = 0.0;
   out_6637199455637433957[109] = 0.0;
   out_6637199455637433957[110] = 0.0;
   out_6637199455637433957[111] = 0.0;
   out_6637199455637433957[112] = 0.0;
   out_6637199455637433957[113] = 0.0;
   out_6637199455637433957[114] = 1.0;
   out_6637199455637433957[115] = 0.0;
   out_6637199455637433957[116] = 0.0;
   out_6637199455637433957[117] = 0.0;
   out_6637199455637433957[118] = 0.0;
   out_6637199455637433957[119] = 0.0;
   out_6637199455637433957[120] = 0.0;
   out_6637199455637433957[121] = 0.0;
   out_6637199455637433957[122] = 0.0;
   out_6637199455637433957[123] = 0.0;
   out_6637199455637433957[124] = 0.0;
   out_6637199455637433957[125] = 0.0;
   out_6637199455637433957[126] = 0.0;
   out_6637199455637433957[127] = 0.0;
   out_6637199455637433957[128] = 0.0;
   out_6637199455637433957[129] = 0.0;
   out_6637199455637433957[130] = 0.0;
   out_6637199455637433957[131] = 0.0;
   out_6637199455637433957[132] = 0.0;
   out_6637199455637433957[133] = 1.0;
   out_6637199455637433957[134] = 0.0;
   out_6637199455637433957[135] = 0.0;
   out_6637199455637433957[136] = 0.0;
   out_6637199455637433957[137] = 0.0;
   out_6637199455637433957[138] = 0.0;
   out_6637199455637433957[139] = 0.0;
   out_6637199455637433957[140] = 0.0;
   out_6637199455637433957[141] = 0.0;
   out_6637199455637433957[142] = 0.0;
   out_6637199455637433957[143] = 0.0;
   out_6637199455637433957[144] = 0.0;
   out_6637199455637433957[145] = 0.0;
   out_6637199455637433957[146] = 0.0;
   out_6637199455637433957[147] = 0.0;
   out_6637199455637433957[148] = 0.0;
   out_6637199455637433957[149] = 0.0;
   out_6637199455637433957[150] = 0.0;
   out_6637199455637433957[151] = 0.0;
   out_6637199455637433957[152] = 1.0;
   out_6637199455637433957[153] = 0.0;
   out_6637199455637433957[154] = 0.0;
   out_6637199455637433957[155] = 0.0;
   out_6637199455637433957[156] = 0.0;
   out_6637199455637433957[157] = 0.0;
   out_6637199455637433957[158] = 0.0;
   out_6637199455637433957[159] = 0.0;
   out_6637199455637433957[160] = 0.0;
   out_6637199455637433957[161] = 0.0;
   out_6637199455637433957[162] = 0.0;
   out_6637199455637433957[163] = 0.0;
   out_6637199455637433957[164] = 0.0;
   out_6637199455637433957[165] = 0.0;
   out_6637199455637433957[166] = 0.0;
   out_6637199455637433957[167] = 0.0;
   out_6637199455637433957[168] = 0.0;
   out_6637199455637433957[169] = 0.0;
   out_6637199455637433957[170] = 0.0;
   out_6637199455637433957[171] = 1.0;
   out_6637199455637433957[172] = 0.0;
   out_6637199455637433957[173] = 0.0;
   out_6637199455637433957[174] = 0.0;
   out_6637199455637433957[175] = 0.0;
   out_6637199455637433957[176] = 0.0;
   out_6637199455637433957[177] = 0.0;
   out_6637199455637433957[178] = 0.0;
   out_6637199455637433957[179] = 0.0;
   out_6637199455637433957[180] = 0.0;
   out_6637199455637433957[181] = 0.0;
   out_6637199455637433957[182] = 0.0;
   out_6637199455637433957[183] = 0.0;
   out_6637199455637433957[184] = 0.0;
   out_6637199455637433957[185] = 0.0;
   out_6637199455637433957[186] = 0.0;
   out_6637199455637433957[187] = 0.0;
   out_6637199455637433957[188] = 0.0;
   out_6637199455637433957[189] = 0.0;
   out_6637199455637433957[190] = 1.0;
   out_6637199455637433957[191] = 0.0;
   out_6637199455637433957[192] = 0.0;
   out_6637199455637433957[193] = 0.0;
   out_6637199455637433957[194] = 0.0;
   out_6637199455637433957[195] = 0.0;
   out_6637199455637433957[196] = 0.0;
   out_6637199455637433957[197] = 0.0;
   out_6637199455637433957[198] = 0.0;
   out_6637199455637433957[199] = 0.0;
   out_6637199455637433957[200] = 0.0;
   out_6637199455637433957[201] = 0.0;
   out_6637199455637433957[202] = 0.0;
   out_6637199455637433957[203] = 0.0;
   out_6637199455637433957[204] = 0.0;
   out_6637199455637433957[205] = 0.0;
   out_6637199455637433957[206] = 0.0;
   out_6637199455637433957[207] = 0.0;
   out_6637199455637433957[208] = 0.0;
   out_6637199455637433957[209] = 1.0;
   out_6637199455637433957[210] = 0.0;
   out_6637199455637433957[211] = 0.0;
   out_6637199455637433957[212] = 0.0;
   out_6637199455637433957[213] = 0.0;
   out_6637199455637433957[214] = 0.0;
   out_6637199455637433957[215] = 0.0;
   out_6637199455637433957[216] = 0.0;
   out_6637199455637433957[217] = 0.0;
   out_6637199455637433957[218] = 0.0;
   out_6637199455637433957[219] = 0.0;
   out_6637199455637433957[220] = 0.0;
   out_6637199455637433957[221] = 0.0;
   out_6637199455637433957[222] = 0.0;
   out_6637199455637433957[223] = 0.0;
   out_6637199455637433957[224] = 0.0;
   out_6637199455637433957[225] = 0.0;
   out_6637199455637433957[226] = 0.0;
   out_6637199455637433957[227] = 0.0;
   out_6637199455637433957[228] = 1.0;
   out_6637199455637433957[229] = 0.0;
   out_6637199455637433957[230] = 0.0;
   out_6637199455637433957[231] = 0.0;
   out_6637199455637433957[232] = 0.0;
   out_6637199455637433957[233] = 0.0;
   out_6637199455637433957[234] = 0.0;
   out_6637199455637433957[235] = 0.0;
   out_6637199455637433957[236] = 0.0;
   out_6637199455637433957[237] = 0.0;
   out_6637199455637433957[238] = 0.0;
   out_6637199455637433957[239] = 0.0;
   out_6637199455637433957[240] = 0.0;
   out_6637199455637433957[241] = 0.0;
   out_6637199455637433957[242] = 0.0;
   out_6637199455637433957[243] = 0.0;
   out_6637199455637433957[244] = 0.0;
   out_6637199455637433957[245] = 0.0;
   out_6637199455637433957[246] = 0.0;
   out_6637199455637433957[247] = 1.0;
   out_6637199455637433957[248] = 0.0;
   out_6637199455637433957[249] = 0.0;
   out_6637199455637433957[250] = 0.0;
   out_6637199455637433957[251] = 0.0;
   out_6637199455637433957[252] = 0.0;
   out_6637199455637433957[253] = 0.0;
   out_6637199455637433957[254] = 0.0;
   out_6637199455637433957[255] = 0.0;
   out_6637199455637433957[256] = 0.0;
   out_6637199455637433957[257] = 0.0;
   out_6637199455637433957[258] = 0.0;
   out_6637199455637433957[259] = 0.0;
   out_6637199455637433957[260] = 0.0;
   out_6637199455637433957[261] = 0.0;
   out_6637199455637433957[262] = 0.0;
   out_6637199455637433957[263] = 0.0;
   out_6637199455637433957[264] = 0.0;
   out_6637199455637433957[265] = 0.0;
   out_6637199455637433957[266] = 1.0;
   out_6637199455637433957[267] = 0.0;
   out_6637199455637433957[268] = 0.0;
   out_6637199455637433957[269] = 0.0;
   out_6637199455637433957[270] = 0.0;
   out_6637199455637433957[271] = 0.0;
   out_6637199455637433957[272] = 0.0;
   out_6637199455637433957[273] = 0.0;
   out_6637199455637433957[274] = 0.0;
   out_6637199455637433957[275] = 0.0;
   out_6637199455637433957[276] = 0.0;
   out_6637199455637433957[277] = 0.0;
   out_6637199455637433957[278] = 0.0;
   out_6637199455637433957[279] = 0.0;
   out_6637199455637433957[280] = 0.0;
   out_6637199455637433957[281] = 0.0;
   out_6637199455637433957[282] = 0.0;
   out_6637199455637433957[283] = 0.0;
   out_6637199455637433957[284] = 0.0;
   out_6637199455637433957[285] = 1.0;
   out_6637199455637433957[286] = 0.0;
   out_6637199455637433957[287] = 0.0;
   out_6637199455637433957[288] = 0.0;
   out_6637199455637433957[289] = 0.0;
   out_6637199455637433957[290] = 0.0;
   out_6637199455637433957[291] = 0.0;
   out_6637199455637433957[292] = 0.0;
   out_6637199455637433957[293] = 0.0;
   out_6637199455637433957[294] = 0.0;
   out_6637199455637433957[295] = 0.0;
   out_6637199455637433957[296] = 0.0;
   out_6637199455637433957[297] = 0.0;
   out_6637199455637433957[298] = 0.0;
   out_6637199455637433957[299] = 0.0;
   out_6637199455637433957[300] = 0.0;
   out_6637199455637433957[301] = 0.0;
   out_6637199455637433957[302] = 0.0;
   out_6637199455637433957[303] = 0.0;
   out_6637199455637433957[304] = 1.0;
   out_6637199455637433957[305] = 0.0;
   out_6637199455637433957[306] = 0.0;
   out_6637199455637433957[307] = 0.0;
   out_6637199455637433957[308] = 0.0;
   out_6637199455637433957[309] = 0.0;
   out_6637199455637433957[310] = 0.0;
   out_6637199455637433957[311] = 0.0;
   out_6637199455637433957[312] = 0.0;
   out_6637199455637433957[313] = 0.0;
   out_6637199455637433957[314] = 0.0;
   out_6637199455637433957[315] = 0.0;
   out_6637199455637433957[316] = 0.0;
   out_6637199455637433957[317] = 0.0;
   out_6637199455637433957[318] = 0.0;
   out_6637199455637433957[319] = 0.0;
   out_6637199455637433957[320] = 0.0;
   out_6637199455637433957[321] = 0.0;
   out_6637199455637433957[322] = 0.0;
   out_6637199455637433957[323] = 1.0;
}
void f_fun(double *state, double dt, double *out_5305222961384819341) {
   out_5305222961384819341[0] = atan2((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), -(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]));
   out_5305222961384819341[1] = asin(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]));
   out_5305222961384819341[2] = atan2(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), -(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]));
   out_5305222961384819341[3] = dt*state[12] + state[3];
   out_5305222961384819341[4] = dt*state[13] + state[4];
   out_5305222961384819341[5] = dt*state[14] + state[5];
   out_5305222961384819341[6] = state[6];
   out_5305222961384819341[7] = state[7];
   out_5305222961384819341[8] = state[8];
   out_5305222961384819341[9] = state[9];
   out_5305222961384819341[10] = state[10];
   out_5305222961384819341[11] = state[11];
   out_5305222961384819341[12] = state[12];
   out_5305222961384819341[13] = state[13];
   out_5305222961384819341[14] = state[14];
   out_5305222961384819341[15] = state[15];
   out_5305222961384819341[16] = state[16];
   out_5305222961384819341[17] = state[17];
}
void F_fun(double *state, double dt, double *out_1807804338490394801) {
   out_1807804338490394801[0] = ((-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*cos(state[0])*cos(state[1]) - sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*cos(state[0])*cos(state[1]) - sin(dt*state[6])*sin(state[0])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_1807804338490394801[1] = ((-sin(dt*state[6])*sin(dt*state[8]) - sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*cos(state[1]) - (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*sin(state[1]) - sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(state[0]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*sin(state[1]) + (-sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) + sin(dt*state[8])*cos(dt*state[6]))*cos(state[1]) - sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(state[0]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_1807804338490394801[2] = 0;
   out_1807804338490394801[3] = 0;
   out_1807804338490394801[4] = 0;
   out_1807804338490394801[5] = 0;
   out_1807804338490394801[6] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(dt*cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) - dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_1807804338490394801[7] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*sin(dt*state[7])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[6])*sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) - dt*sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[7])*cos(dt*state[6])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[8])*sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]) - dt*sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_1807804338490394801[8] = ((dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((dt*sin(dt*state[6])*sin(dt*state[8]) + dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_1807804338490394801[9] = 0;
   out_1807804338490394801[10] = 0;
   out_1807804338490394801[11] = 0;
   out_1807804338490394801[12] = 0;
   out_1807804338490394801[13] = 0;
   out_1807804338490394801[14] = 0;
   out_1807804338490394801[15] = 0;
   out_1807804338490394801[16] = 0;
   out_1807804338490394801[17] = 0;
   out_1807804338490394801[18] = (-sin(dt*state[7])*sin(state[0])*cos(state[1]) - sin(dt*state[8])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_1807804338490394801[19] = (-sin(dt*state[7])*sin(state[1])*cos(state[0]) + sin(dt*state[8])*sin(state[0])*sin(state[1])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_1807804338490394801[20] = 0;
   out_1807804338490394801[21] = 0;
   out_1807804338490394801[22] = 0;
   out_1807804338490394801[23] = 0;
   out_1807804338490394801[24] = 0;
   out_1807804338490394801[25] = (dt*sin(dt*state[7])*sin(dt*state[8])*sin(state[0])*cos(state[1]) - dt*sin(dt*state[7])*sin(state[1])*cos(dt*state[8]) + dt*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_1807804338490394801[26] = (-dt*sin(dt*state[8])*sin(state[1])*cos(dt*state[7]) - dt*sin(state[0])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_1807804338490394801[27] = 0;
   out_1807804338490394801[28] = 0;
   out_1807804338490394801[29] = 0;
   out_1807804338490394801[30] = 0;
   out_1807804338490394801[31] = 0;
   out_1807804338490394801[32] = 0;
   out_1807804338490394801[33] = 0;
   out_1807804338490394801[34] = 0;
   out_1807804338490394801[35] = 0;
   out_1807804338490394801[36] = ((sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_1807804338490394801[37] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-sin(dt*state[7])*sin(state[2])*cos(state[0])*cos(state[1]) + sin(dt*state[8])*sin(state[0])*sin(state[2])*cos(dt*state[7])*cos(state[1]) - sin(state[1])*sin(state[2])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(-sin(dt*state[7])*cos(state[0])*cos(state[1])*cos(state[2]) + sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1])*cos(state[2]) - sin(state[1])*cos(dt*state[7])*cos(dt*state[8])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_1807804338490394801[38] = ((-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (-sin(state[0])*sin(state[1])*sin(state[2]) - cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_1807804338490394801[39] = 0;
   out_1807804338490394801[40] = 0;
   out_1807804338490394801[41] = 0;
   out_1807804338490394801[42] = 0;
   out_1807804338490394801[43] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(dt*(sin(state[0])*cos(state[2]) - sin(state[1])*sin(state[2])*cos(state[0]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*sin(state[2])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(dt*(-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_1807804338490394801[44] = (dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*sin(state[2])*cos(dt*state[7])*cos(state[1]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + (dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[7])*cos(state[1])*cos(state[2]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_1807804338490394801[45] = 0;
   out_1807804338490394801[46] = 0;
   out_1807804338490394801[47] = 0;
   out_1807804338490394801[48] = 0;
   out_1807804338490394801[49] = 0;
   out_1807804338490394801[50] = 0;
   out_1807804338490394801[51] = 0;
   out_1807804338490394801[52] = 0;
   out_1807804338490394801[53] = 0;
   out_1807804338490394801[54] = 0;
   out_1807804338490394801[55] = 0;
   out_1807804338490394801[56] = 0;
   out_1807804338490394801[57] = 1;
   out_1807804338490394801[58] = 0;
   out_1807804338490394801[59] = 0;
   out_1807804338490394801[60] = 0;
   out_1807804338490394801[61] = 0;
   out_1807804338490394801[62] = 0;
   out_1807804338490394801[63] = 0;
   out_1807804338490394801[64] = 0;
   out_1807804338490394801[65] = 0;
   out_1807804338490394801[66] = dt;
   out_1807804338490394801[67] = 0;
   out_1807804338490394801[68] = 0;
   out_1807804338490394801[69] = 0;
   out_1807804338490394801[70] = 0;
   out_1807804338490394801[71] = 0;
   out_1807804338490394801[72] = 0;
   out_1807804338490394801[73] = 0;
   out_1807804338490394801[74] = 0;
   out_1807804338490394801[75] = 0;
   out_1807804338490394801[76] = 1;
   out_1807804338490394801[77] = 0;
   out_1807804338490394801[78] = 0;
   out_1807804338490394801[79] = 0;
   out_1807804338490394801[80] = 0;
   out_1807804338490394801[81] = 0;
   out_1807804338490394801[82] = 0;
   out_1807804338490394801[83] = 0;
   out_1807804338490394801[84] = 0;
   out_1807804338490394801[85] = dt;
   out_1807804338490394801[86] = 0;
   out_1807804338490394801[87] = 0;
   out_1807804338490394801[88] = 0;
   out_1807804338490394801[89] = 0;
   out_1807804338490394801[90] = 0;
   out_1807804338490394801[91] = 0;
   out_1807804338490394801[92] = 0;
   out_1807804338490394801[93] = 0;
   out_1807804338490394801[94] = 0;
   out_1807804338490394801[95] = 1;
   out_1807804338490394801[96] = 0;
   out_1807804338490394801[97] = 0;
   out_1807804338490394801[98] = 0;
   out_1807804338490394801[99] = 0;
   out_1807804338490394801[100] = 0;
   out_1807804338490394801[101] = 0;
   out_1807804338490394801[102] = 0;
   out_1807804338490394801[103] = 0;
   out_1807804338490394801[104] = dt;
   out_1807804338490394801[105] = 0;
   out_1807804338490394801[106] = 0;
   out_1807804338490394801[107] = 0;
   out_1807804338490394801[108] = 0;
   out_1807804338490394801[109] = 0;
   out_1807804338490394801[110] = 0;
   out_1807804338490394801[111] = 0;
   out_1807804338490394801[112] = 0;
   out_1807804338490394801[113] = 0;
   out_1807804338490394801[114] = 1;
   out_1807804338490394801[115] = 0;
   out_1807804338490394801[116] = 0;
   out_1807804338490394801[117] = 0;
   out_1807804338490394801[118] = 0;
   out_1807804338490394801[119] = 0;
   out_1807804338490394801[120] = 0;
   out_1807804338490394801[121] = 0;
   out_1807804338490394801[122] = 0;
   out_1807804338490394801[123] = 0;
   out_1807804338490394801[124] = 0;
   out_1807804338490394801[125] = 0;
   out_1807804338490394801[126] = 0;
   out_1807804338490394801[127] = 0;
   out_1807804338490394801[128] = 0;
   out_1807804338490394801[129] = 0;
   out_1807804338490394801[130] = 0;
   out_1807804338490394801[131] = 0;
   out_1807804338490394801[132] = 0;
   out_1807804338490394801[133] = 1;
   out_1807804338490394801[134] = 0;
   out_1807804338490394801[135] = 0;
   out_1807804338490394801[136] = 0;
   out_1807804338490394801[137] = 0;
   out_1807804338490394801[138] = 0;
   out_1807804338490394801[139] = 0;
   out_1807804338490394801[140] = 0;
   out_1807804338490394801[141] = 0;
   out_1807804338490394801[142] = 0;
   out_1807804338490394801[143] = 0;
   out_1807804338490394801[144] = 0;
   out_1807804338490394801[145] = 0;
   out_1807804338490394801[146] = 0;
   out_1807804338490394801[147] = 0;
   out_1807804338490394801[148] = 0;
   out_1807804338490394801[149] = 0;
   out_1807804338490394801[150] = 0;
   out_1807804338490394801[151] = 0;
   out_1807804338490394801[152] = 1;
   out_1807804338490394801[153] = 0;
   out_1807804338490394801[154] = 0;
   out_1807804338490394801[155] = 0;
   out_1807804338490394801[156] = 0;
   out_1807804338490394801[157] = 0;
   out_1807804338490394801[158] = 0;
   out_1807804338490394801[159] = 0;
   out_1807804338490394801[160] = 0;
   out_1807804338490394801[161] = 0;
   out_1807804338490394801[162] = 0;
   out_1807804338490394801[163] = 0;
   out_1807804338490394801[164] = 0;
   out_1807804338490394801[165] = 0;
   out_1807804338490394801[166] = 0;
   out_1807804338490394801[167] = 0;
   out_1807804338490394801[168] = 0;
   out_1807804338490394801[169] = 0;
   out_1807804338490394801[170] = 0;
   out_1807804338490394801[171] = 1;
   out_1807804338490394801[172] = 0;
   out_1807804338490394801[173] = 0;
   out_1807804338490394801[174] = 0;
   out_1807804338490394801[175] = 0;
   out_1807804338490394801[176] = 0;
   out_1807804338490394801[177] = 0;
   out_1807804338490394801[178] = 0;
   out_1807804338490394801[179] = 0;
   out_1807804338490394801[180] = 0;
   out_1807804338490394801[181] = 0;
   out_1807804338490394801[182] = 0;
   out_1807804338490394801[183] = 0;
   out_1807804338490394801[184] = 0;
   out_1807804338490394801[185] = 0;
   out_1807804338490394801[186] = 0;
   out_1807804338490394801[187] = 0;
   out_1807804338490394801[188] = 0;
   out_1807804338490394801[189] = 0;
   out_1807804338490394801[190] = 1;
   out_1807804338490394801[191] = 0;
   out_1807804338490394801[192] = 0;
   out_1807804338490394801[193] = 0;
   out_1807804338490394801[194] = 0;
   out_1807804338490394801[195] = 0;
   out_1807804338490394801[196] = 0;
   out_1807804338490394801[197] = 0;
   out_1807804338490394801[198] = 0;
   out_1807804338490394801[199] = 0;
   out_1807804338490394801[200] = 0;
   out_1807804338490394801[201] = 0;
   out_1807804338490394801[202] = 0;
   out_1807804338490394801[203] = 0;
   out_1807804338490394801[204] = 0;
   out_1807804338490394801[205] = 0;
   out_1807804338490394801[206] = 0;
   out_1807804338490394801[207] = 0;
   out_1807804338490394801[208] = 0;
   out_1807804338490394801[209] = 1;
   out_1807804338490394801[210] = 0;
   out_1807804338490394801[211] = 0;
   out_1807804338490394801[212] = 0;
   out_1807804338490394801[213] = 0;
   out_1807804338490394801[214] = 0;
   out_1807804338490394801[215] = 0;
   out_1807804338490394801[216] = 0;
   out_1807804338490394801[217] = 0;
   out_1807804338490394801[218] = 0;
   out_1807804338490394801[219] = 0;
   out_1807804338490394801[220] = 0;
   out_1807804338490394801[221] = 0;
   out_1807804338490394801[222] = 0;
   out_1807804338490394801[223] = 0;
   out_1807804338490394801[224] = 0;
   out_1807804338490394801[225] = 0;
   out_1807804338490394801[226] = 0;
   out_1807804338490394801[227] = 0;
   out_1807804338490394801[228] = 1;
   out_1807804338490394801[229] = 0;
   out_1807804338490394801[230] = 0;
   out_1807804338490394801[231] = 0;
   out_1807804338490394801[232] = 0;
   out_1807804338490394801[233] = 0;
   out_1807804338490394801[234] = 0;
   out_1807804338490394801[235] = 0;
   out_1807804338490394801[236] = 0;
   out_1807804338490394801[237] = 0;
   out_1807804338490394801[238] = 0;
   out_1807804338490394801[239] = 0;
   out_1807804338490394801[240] = 0;
   out_1807804338490394801[241] = 0;
   out_1807804338490394801[242] = 0;
   out_1807804338490394801[243] = 0;
   out_1807804338490394801[244] = 0;
   out_1807804338490394801[245] = 0;
   out_1807804338490394801[246] = 0;
   out_1807804338490394801[247] = 1;
   out_1807804338490394801[248] = 0;
   out_1807804338490394801[249] = 0;
   out_1807804338490394801[250] = 0;
   out_1807804338490394801[251] = 0;
   out_1807804338490394801[252] = 0;
   out_1807804338490394801[253] = 0;
   out_1807804338490394801[254] = 0;
   out_1807804338490394801[255] = 0;
   out_1807804338490394801[256] = 0;
   out_1807804338490394801[257] = 0;
   out_1807804338490394801[258] = 0;
   out_1807804338490394801[259] = 0;
   out_1807804338490394801[260] = 0;
   out_1807804338490394801[261] = 0;
   out_1807804338490394801[262] = 0;
   out_1807804338490394801[263] = 0;
   out_1807804338490394801[264] = 0;
   out_1807804338490394801[265] = 0;
   out_1807804338490394801[266] = 1;
   out_1807804338490394801[267] = 0;
   out_1807804338490394801[268] = 0;
   out_1807804338490394801[269] = 0;
   out_1807804338490394801[270] = 0;
   out_1807804338490394801[271] = 0;
   out_1807804338490394801[272] = 0;
   out_1807804338490394801[273] = 0;
   out_1807804338490394801[274] = 0;
   out_1807804338490394801[275] = 0;
   out_1807804338490394801[276] = 0;
   out_1807804338490394801[277] = 0;
   out_1807804338490394801[278] = 0;
   out_1807804338490394801[279] = 0;
   out_1807804338490394801[280] = 0;
   out_1807804338490394801[281] = 0;
   out_1807804338490394801[282] = 0;
   out_1807804338490394801[283] = 0;
   out_1807804338490394801[284] = 0;
   out_1807804338490394801[285] = 1;
   out_1807804338490394801[286] = 0;
   out_1807804338490394801[287] = 0;
   out_1807804338490394801[288] = 0;
   out_1807804338490394801[289] = 0;
   out_1807804338490394801[290] = 0;
   out_1807804338490394801[291] = 0;
   out_1807804338490394801[292] = 0;
   out_1807804338490394801[293] = 0;
   out_1807804338490394801[294] = 0;
   out_1807804338490394801[295] = 0;
   out_1807804338490394801[296] = 0;
   out_1807804338490394801[297] = 0;
   out_1807804338490394801[298] = 0;
   out_1807804338490394801[299] = 0;
   out_1807804338490394801[300] = 0;
   out_1807804338490394801[301] = 0;
   out_1807804338490394801[302] = 0;
   out_1807804338490394801[303] = 0;
   out_1807804338490394801[304] = 1;
   out_1807804338490394801[305] = 0;
   out_1807804338490394801[306] = 0;
   out_1807804338490394801[307] = 0;
   out_1807804338490394801[308] = 0;
   out_1807804338490394801[309] = 0;
   out_1807804338490394801[310] = 0;
   out_1807804338490394801[311] = 0;
   out_1807804338490394801[312] = 0;
   out_1807804338490394801[313] = 0;
   out_1807804338490394801[314] = 0;
   out_1807804338490394801[315] = 0;
   out_1807804338490394801[316] = 0;
   out_1807804338490394801[317] = 0;
   out_1807804338490394801[318] = 0;
   out_1807804338490394801[319] = 0;
   out_1807804338490394801[320] = 0;
   out_1807804338490394801[321] = 0;
   out_1807804338490394801[322] = 0;
   out_1807804338490394801[323] = 1;
}
void h_4(double *state, double *unused, double *out_5058342271068388769) {
   out_5058342271068388769[0] = state[6] + state[9];
   out_5058342271068388769[1] = state[7] + state[10];
   out_5058342271068388769[2] = state[8] + state[11];
}
void H_4(double *state, double *unused, double *out_7391360457692146564) {
   out_7391360457692146564[0] = 0;
   out_7391360457692146564[1] = 0;
   out_7391360457692146564[2] = 0;
   out_7391360457692146564[3] = 0;
   out_7391360457692146564[4] = 0;
   out_7391360457692146564[5] = 0;
   out_7391360457692146564[6] = 1;
   out_7391360457692146564[7] = 0;
   out_7391360457692146564[8] = 0;
   out_7391360457692146564[9] = 1;
   out_7391360457692146564[10] = 0;
   out_7391360457692146564[11] = 0;
   out_7391360457692146564[12] = 0;
   out_7391360457692146564[13] = 0;
   out_7391360457692146564[14] = 0;
   out_7391360457692146564[15] = 0;
   out_7391360457692146564[16] = 0;
   out_7391360457692146564[17] = 0;
   out_7391360457692146564[18] = 0;
   out_7391360457692146564[19] = 0;
   out_7391360457692146564[20] = 0;
   out_7391360457692146564[21] = 0;
   out_7391360457692146564[22] = 0;
   out_7391360457692146564[23] = 0;
   out_7391360457692146564[24] = 0;
   out_7391360457692146564[25] = 1;
   out_7391360457692146564[26] = 0;
   out_7391360457692146564[27] = 0;
   out_7391360457692146564[28] = 1;
   out_7391360457692146564[29] = 0;
   out_7391360457692146564[30] = 0;
   out_7391360457692146564[31] = 0;
   out_7391360457692146564[32] = 0;
   out_7391360457692146564[33] = 0;
   out_7391360457692146564[34] = 0;
   out_7391360457692146564[35] = 0;
   out_7391360457692146564[36] = 0;
   out_7391360457692146564[37] = 0;
   out_7391360457692146564[38] = 0;
   out_7391360457692146564[39] = 0;
   out_7391360457692146564[40] = 0;
   out_7391360457692146564[41] = 0;
   out_7391360457692146564[42] = 0;
   out_7391360457692146564[43] = 0;
   out_7391360457692146564[44] = 1;
   out_7391360457692146564[45] = 0;
   out_7391360457692146564[46] = 0;
   out_7391360457692146564[47] = 1;
   out_7391360457692146564[48] = 0;
   out_7391360457692146564[49] = 0;
   out_7391360457692146564[50] = 0;
   out_7391360457692146564[51] = 0;
   out_7391360457692146564[52] = 0;
   out_7391360457692146564[53] = 0;
}
void h_10(double *state, double *unused, double *out_1525123481964624982) {
   out_1525123481964624982[0] = 9.8100000000000005*sin(state[1]) - state[4]*state[8] + state[5]*state[7] + state[12] + state[15];
   out_1525123481964624982[1] = -9.8100000000000005*sin(state[0])*cos(state[1]) + state[3]*state[8] - state[5]*state[6] + state[13] + state[16];
   out_1525123481964624982[2] = -9.8100000000000005*cos(state[0])*cos(state[1]) - state[3]*state[7] + state[4]*state[6] + state[14] + state[17];
}
void H_10(double *state, double *unused, double *out_5132557100199982624) {
   out_5132557100199982624[0] = 0;
   out_5132557100199982624[1] = 9.8100000000000005*cos(state[1]);
   out_5132557100199982624[2] = 0;
   out_5132557100199982624[3] = 0;
   out_5132557100199982624[4] = -state[8];
   out_5132557100199982624[5] = state[7];
   out_5132557100199982624[6] = 0;
   out_5132557100199982624[7] = state[5];
   out_5132557100199982624[8] = -state[4];
   out_5132557100199982624[9] = 0;
   out_5132557100199982624[10] = 0;
   out_5132557100199982624[11] = 0;
   out_5132557100199982624[12] = 1;
   out_5132557100199982624[13] = 0;
   out_5132557100199982624[14] = 0;
   out_5132557100199982624[15] = 1;
   out_5132557100199982624[16] = 0;
   out_5132557100199982624[17] = 0;
   out_5132557100199982624[18] = -9.8100000000000005*cos(state[0])*cos(state[1]);
   out_5132557100199982624[19] = 9.8100000000000005*sin(state[0])*sin(state[1]);
   out_5132557100199982624[20] = 0;
   out_5132557100199982624[21] = state[8];
   out_5132557100199982624[22] = 0;
   out_5132557100199982624[23] = -state[6];
   out_5132557100199982624[24] = -state[5];
   out_5132557100199982624[25] = 0;
   out_5132557100199982624[26] = state[3];
   out_5132557100199982624[27] = 0;
   out_5132557100199982624[28] = 0;
   out_5132557100199982624[29] = 0;
   out_5132557100199982624[30] = 0;
   out_5132557100199982624[31] = 1;
   out_5132557100199982624[32] = 0;
   out_5132557100199982624[33] = 0;
   out_5132557100199982624[34] = 1;
   out_5132557100199982624[35] = 0;
   out_5132557100199982624[36] = 9.8100000000000005*sin(state[0])*cos(state[1]);
   out_5132557100199982624[37] = 9.8100000000000005*sin(state[1])*cos(state[0]);
   out_5132557100199982624[38] = 0;
   out_5132557100199982624[39] = -state[7];
   out_5132557100199982624[40] = state[6];
   out_5132557100199982624[41] = 0;
   out_5132557100199982624[42] = state[4];
   out_5132557100199982624[43] = -state[3];
   out_5132557100199982624[44] = 0;
   out_5132557100199982624[45] = 0;
   out_5132557100199982624[46] = 0;
   out_5132557100199982624[47] = 0;
   out_5132557100199982624[48] = 0;
   out_5132557100199982624[49] = 0;
   out_5132557100199982624[50] = 1;
   out_5132557100199982624[51] = 0;
   out_5132557100199982624[52] = 0;
   out_5132557100199982624[53] = 1;
}
void h_13(double *state, double *unused, double *out_5525869093596762301) {
   out_5525869093596762301[0] = state[3];
   out_5525869093596762301[1] = state[4];
   out_5525869093596762301[2] = state[5];
}
void H_13(double *state, double *unused, double *out_7843109790685072251) {
   out_7843109790685072251[0] = 0;
   out_7843109790685072251[1] = 0;
   out_7843109790685072251[2] = 0;
   out_7843109790685072251[3] = 1;
   out_7843109790685072251[4] = 0;
   out_7843109790685072251[5] = 0;
   out_7843109790685072251[6] = 0;
   out_7843109790685072251[7] = 0;
   out_7843109790685072251[8] = 0;
   out_7843109790685072251[9] = 0;
   out_7843109790685072251[10] = 0;
   out_7843109790685072251[11] = 0;
   out_7843109790685072251[12] = 0;
   out_7843109790685072251[13] = 0;
   out_7843109790685072251[14] = 0;
   out_7843109790685072251[15] = 0;
   out_7843109790685072251[16] = 0;
   out_7843109790685072251[17] = 0;
   out_7843109790685072251[18] = 0;
   out_7843109790685072251[19] = 0;
   out_7843109790685072251[20] = 0;
   out_7843109790685072251[21] = 0;
   out_7843109790685072251[22] = 1;
   out_7843109790685072251[23] = 0;
   out_7843109790685072251[24] = 0;
   out_7843109790685072251[25] = 0;
   out_7843109790685072251[26] = 0;
   out_7843109790685072251[27] = 0;
   out_7843109790685072251[28] = 0;
   out_7843109790685072251[29] = 0;
   out_7843109790685072251[30] = 0;
   out_7843109790685072251[31] = 0;
   out_7843109790685072251[32] = 0;
   out_7843109790685072251[33] = 0;
   out_7843109790685072251[34] = 0;
   out_7843109790685072251[35] = 0;
   out_7843109790685072251[36] = 0;
   out_7843109790685072251[37] = 0;
   out_7843109790685072251[38] = 0;
   out_7843109790685072251[39] = 0;
   out_7843109790685072251[40] = 0;
   out_7843109790685072251[41] = 1;
   out_7843109790685072251[42] = 0;
   out_7843109790685072251[43] = 0;
   out_7843109790685072251[44] = 0;
   out_7843109790685072251[45] = 0;
   out_7843109790685072251[46] = 0;
   out_7843109790685072251[47] = 0;
   out_7843109790685072251[48] = 0;
   out_7843109790685072251[49] = 0;
   out_7843109790685072251[50] = 0;
   out_7843109790685072251[51] = 0;
   out_7843109790685072251[52] = 0;
   out_7843109790685072251[53] = 0;
}
void h_14(double *state, double *unused, double *out_6240986280688665432) {
   out_6240986280688665432[0] = state[6];
   out_6240986280688665432[1] = state[7];
   out_6240986280688665432[2] = state[8];
}
void H_14(double *state, double *unused, double *out_7092142759677920523) {
   out_7092142759677920523[0] = 0;
   out_7092142759677920523[1] = 0;
   out_7092142759677920523[2] = 0;
   out_7092142759677920523[3] = 0;
   out_7092142759677920523[4] = 0;
   out_7092142759677920523[5] = 0;
   out_7092142759677920523[6] = 1;
   out_7092142759677920523[7] = 0;
   out_7092142759677920523[8] = 0;
   out_7092142759677920523[9] = 0;
   out_7092142759677920523[10] = 0;
   out_7092142759677920523[11] = 0;
   out_7092142759677920523[12] = 0;
   out_7092142759677920523[13] = 0;
   out_7092142759677920523[14] = 0;
   out_7092142759677920523[15] = 0;
   out_7092142759677920523[16] = 0;
   out_7092142759677920523[17] = 0;
   out_7092142759677920523[18] = 0;
   out_7092142759677920523[19] = 0;
   out_7092142759677920523[20] = 0;
   out_7092142759677920523[21] = 0;
   out_7092142759677920523[22] = 0;
   out_7092142759677920523[23] = 0;
   out_7092142759677920523[24] = 0;
   out_7092142759677920523[25] = 1;
   out_7092142759677920523[26] = 0;
   out_7092142759677920523[27] = 0;
   out_7092142759677920523[28] = 0;
   out_7092142759677920523[29] = 0;
   out_7092142759677920523[30] = 0;
   out_7092142759677920523[31] = 0;
   out_7092142759677920523[32] = 0;
   out_7092142759677920523[33] = 0;
   out_7092142759677920523[34] = 0;
   out_7092142759677920523[35] = 0;
   out_7092142759677920523[36] = 0;
   out_7092142759677920523[37] = 0;
   out_7092142759677920523[38] = 0;
   out_7092142759677920523[39] = 0;
   out_7092142759677920523[40] = 0;
   out_7092142759677920523[41] = 0;
   out_7092142759677920523[42] = 0;
   out_7092142759677920523[43] = 0;
   out_7092142759677920523[44] = 1;
   out_7092142759677920523[45] = 0;
   out_7092142759677920523[46] = 0;
   out_7092142759677920523[47] = 0;
   out_7092142759677920523[48] = 0;
   out_7092142759677920523[49] = 0;
   out_7092142759677920523[50] = 0;
   out_7092142759677920523[51] = 0;
   out_7092142759677920523[52] = 0;
   out_7092142759677920523[53] = 0;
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
void pose_err_fun(double *nom_x, double *delta_x, double *out_7709584353197367881) {
  err_fun(nom_x, delta_x, out_7709584353197367881);
}
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_4628944939154242342) {
  inv_err_fun(nom_x, true_x, out_4628944939154242342);
}
void pose_H_mod_fun(double *state, double *out_6637199455637433957) {
  H_mod_fun(state, out_6637199455637433957);
}
void pose_f_fun(double *state, double dt, double *out_5305222961384819341) {
  f_fun(state,  dt, out_5305222961384819341);
}
void pose_F_fun(double *state, double dt, double *out_1807804338490394801) {
  F_fun(state,  dt, out_1807804338490394801);
}
void pose_h_4(double *state, double *unused, double *out_5058342271068388769) {
  h_4(state, unused, out_5058342271068388769);
}
void pose_H_4(double *state, double *unused, double *out_7391360457692146564) {
  H_4(state, unused, out_7391360457692146564);
}
void pose_h_10(double *state, double *unused, double *out_1525123481964624982) {
  h_10(state, unused, out_1525123481964624982);
}
void pose_H_10(double *state, double *unused, double *out_5132557100199982624) {
  H_10(state, unused, out_5132557100199982624);
}
void pose_h_13(double *state, double *unused, double *out_5525869093596762301) {
  h_13(state, unused, out_5525869093596762301);
}
void pose_H_13(double *state, double *unused, double *out_7843109790685072251) {
  H_13(state, unused, out_7843109790685072251);
}
void pose_h_14(double *state, double *unused, double *out_6240986280688665432) {
  h_14(state, unused, out_6240986280688665432);
}
void pose_H_14(double *state, double *unused, double *out_7092142759677920523) {
  H_14(state, unused, out_7092142759677920523);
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
