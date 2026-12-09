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
void err_fun(double *nom_x, double *delta_x, double *out_3340371771934861605) {
   out_3340371771934861605[0] = delta_x[0] + nom_x[0];
   out_3340371771934861605[1] = delta_x[1] + nom_x[1];
   out_3340371771934861605[2] = delta_x[2] + nom_x[2];
   out_3340371771934861605[3] = delta_x[3] + nom_x[3];
   out_3340371771934861605[4] = delta_x[4] + nom_x[4];
   out_3340371771934861605[5] = delta_x[5] + nom_x[5];
   out_3340371771934861605[6] = delta_x[6] + nom_x[6];
   out_3340371771934861605[7] = delta_x[7] + nom_x[7];
   out_3340371771934861605[8] = delta_x[8] + nom_x[8];
   out_3340371771934861605[9] = delta_x[9] + nom_x[9];
   out_3340371771934861605[10] = delta_x[10] + nom_x[10];
   out_3340371771934861605[11] = delta_x[11] + nom_x[11];
   out_3340371771934861605[12] = delta_x[12] + nom_x[12];
   out_3340371771934861605[13] = delta_x[13] + nom_x[13];
   out_3340371771934861605[14] = delta_x[14] + nom_x[14];
   out_3340371771934861605[15] = delta_x[15] + nom_x[15];
   out_3340371771934861605[16] = delta_x[16] + nom_x[16];
   out_3340371771934861605[17] = delta_x[17] + nom_x[17];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_5330266366073462260) {
   out_5330266366073462260[0] = -nom_x[0] + true_x[0];
   out_5330266366073462260[1] = -nom_x[1] + true_x[1];
   out_5330266366073462260[2] = -nom_x[2] + true_x[2];
   out_5330266366073462260[3] = -nom_x[3] + true_x[3];
   out_5330266366073462260[4] = -nom_x[4] + true_x[4];
   out_5330266366073462260[5] = -nom_x[5] + true_x[5];
   out_5330266366073462260[6] = -nom_x[6] + true_x[6];
   out_5330266366073462260[7] = -nom_x[7] + true_x[7];
   out_5330266366073462260[8] = -nom_x[8] + true_x[8];
   out_5330266366073462260[9] = -nom_x[9] + true_x[9];
   out_5330266366073462260[10] = -nom_x[10] + true_x[10];
   out_5330266366073462260[11] = -nom_x[11] + true_x[11];
   out_5330266366073462260[12] = -nom_x[12] + true_x[12];
   out_5330266366073462260[13] = -nom_x[13] + true_x[13];
   out_5330266366073462260[14] = -nom_x[14] + true_x[14];
   out_5330266366073462260[15] = -nom_x[15] + true_x[15];
   out_5330266366073462260[16] = -nom_x[16] + true_x[16];
   out_5330266366073462260[17] = -nom_x[17] + true_x[17];
}
void H_mod_fun(double *state, double *out_4688789732898684536) {
   out_4688789732898684536[0] = 1.0;
   out_4688789732898684536[1] = 0.0;
   out_4688789732898684536[2] = 0.0;
   out_4688789732898684536[3] = 0.0;
   out_4688789732898684536[4] = 0.0;
   out_4688789732898684536[5] = 0.0;
   out_4688789732898684536[6] = 0.0;
   out_4688789732898684536[7] = 0.0;
   out_4688789732898684536[8] = 0.0;
   out_4688789732898684536[9] = 0.0;
   out_4688789732898684536[10] = 0.0;
   out_4688789732898684536[11] = 0.0;
   out_4688789732898684536[12] = 0.0;
   out_4688789732898684536[13] = 0.0;
   out_4688789732898684536[14] = 0.0;
   out_4688789732898684536[15] = 0.0;
   out_4688789732898684536[16] = 0.0;
   out_4688789732898684536[17] = 0.0;
   out_4688789732898684536[18] = 0.0;
   out_4688789732898684536[19] = 1.0;
   out_4688789732898684536[20] = 0.0;
   out_4688789732898684536[21] = 0.0;
   out_4688789732898684536[22] = 0.0;
   out_4688789732898684536[23] = 0.0;
   out_4688789732898684536[24] = 0.0;
   out_4688789732898684536[25] = 0.0;
   out_4688789732898684536[26] = 0.0;
   out_4688789732898684536[27] = 0.0;
   out_4688789732898684536[28] = 0.0;
   out_4688789732898684536[29] = 0.0;
   out_4688789732898684536[30] = 0.0;
   out_4688789732898684536[31] = 0.0;
   out_4688789732898684536[32] = 0.0;
   out_4688789732898684536[33] = 0.0;
   out_4688789732898684536[34] = 0.0;
   out_4688789732898684536[35] = 0.0;
   out_4688789732898684536[36] = 0.0;
   out_4688789732898684536[37] = 0.0;
   out_4688789732898684536[38] = 1.0;
   out_4688789732898684536[39] = 0.0;
   out_4688789732898684536[40] = 0.0;
   out_4688789732898684536[41] = 0.0;
   out_4688789732898684536[42] = 0.0;
   out_4688789732898684536[43] = 0.0;
   out_4688789732898684536[44] = 0.0;
   out_4688789732898684536[45] = 0.0;
   out_4688789732898684536[46] = 0.0;
   out_4688789732898684536[47] = 0.0;
   out_4688789732898684536[48] = 0.0;
   out_4688789732898684536[49] = 0.0;
   out_4688789732898684536[50] = 0.0;
   out_4688789732898684536[51] = 0.0;
   out_4688789732898684536[52] = 0.0;
   out_4688789732898684536[53] = 0.0;
   out_4688789732898684536[54] = 0.0;
   out_4688789732898684536[55] = 0.0;
   out_4688789732898684536[56] = 0.0;
   out_4688789732898684536[57] = 1.0;
   out_4688789732898684536[58] = 0.0;
   out_4688789732898684536[59] = 0.0;
   out_4688789732898684536[60] = 0.0;
   out_4688789732898684536[61] = 0.0;
   out_4688789732898684536[62] = 0.0;
   out_4688789732898684536[63] = 0.0;
   out_4688789732898684536[64] = 0.0;
   out_4688789732898684536[65] = 0.0;
   out_4688789732898684536[66] = 0.0;
   out_4688789732898684536[67] = 0.0;
   out_4688789732898684536[68] = 0.0;
   out_4688789732898684536[69] = 0.0;
   out_4688789732898684536[70] = 0.0;
   out_4688789732898684536[71] = 0.0;
   out_4688789732898684536[72] = 0.0;
   out_4688789732898684536[73] = 0.0;
   out_4688789732898684536[74] = 0.0;
   out_4688789732898684536[75] = 0.0;
   out_4688789732898684536[76] = 1.0;
   out_4688789732898684536[77] = 0.0;
   out_4688789732898684536[78] = 0.0;
   out_4688789732898684536[79] = 0.0;
   out_4688789732898684536[80] = 0.0;
   out_4688789732898684536[81] = 0.0;
   out_4688789732898684536[82] = 0.0;
   out_4688789732898684536[83] = 0.0;
   out_4688789732898684536[84] = 0.0;
   out_4688789732898684536[85] = 0.0;
   out_4688789732898684536[86] = 0.0;
   out_4688789732898684536[87] = 0.0;
   out_4688789732898684536[88] = 0.0;
   out_4688789732898684536[89] = 0.0;
   out_4688789732898684536[90] = 0.0;
   out_4688789732898684536[91] = 0.0;
   out_4688789732898684536[92] = 0.0;
   out_4688789732898684536[93] = 0.0;
   out_4688789732898684536[94] = 0.0;
   out_4688789732898684536[95] = 1.0;
   out_4688789732898684536[96] = 0.0;
   out_4688789732898684536[97] = 0.0;
   out_4688789732898684536[98] = 0.0;
   out_4688789732898684536[99] = 0.0;
   out_4688789732898684536[100] = 0.0;
   out_4688789732898684536[101] = 0.0;
   out_4688789732898684536[102] = 0.0;
   out_4688789732898684536[103] = 0.0;
   out_4688789732898684536[104] = 0.0;
   out_4688789732898684536[105] = 0.0;
   out_4688789732898684536[106] = 0.0;
   out_4688789732898684536[107] = 0.0;
   out_4688789732898684536[108] = 0.0;
   out_4688789732898684536[109] = 0.0;
   out_4688789732898684536[110] = 0.0;
   out_4688789732898684536[111] = 0.0;
   out_4688789732898684536[112] = 0.0;
   out_4688789732898684536[113] = 0.0;
   out_4688789732898684536[114] = 1.0;
   out_4688789732898684536[115] = 0.0;
   out_4688789732898684536[116] = 0.0;
   out_4688789732898684536[117] = 0.0;
   out_4688789732898684536[118] = 0.0;
   out_4688789732898684536[119] = 0.0;
   out_4688789732898684536[120] = 0.0;
   out_4688789732898684536[121] = 0.0;
   out_4688789732898684536[122] = 0.0;
   out_4688789732898684536[123] = 0.0;
   out_4688789732898684536[124] = 0.0;
   out_4688789732898684536[125] = 0.0;
   out_4688789732898684536[126] = 0.0;
   out_4688789732898684536[127] = 0.0;
   out_4688789732898684536[128] = 0.0;
   out_4688789732898684536[129] = 0.0;
   out_4688789732898684536[130] = 0.0;
   out_4688789732898684536[131] = 0.0;
   out_4688789732898684536[132] = 0.0;
   out_4688789732898684536[133] = 1.0;
   out_4688789732898684536[134] = 0.0;
   out_4688789732898684536[135] = 0.0;
   out_4688789732898684536[136] = 0.0;
   out_4688789732898684536[137] = 0.0;
   out_4688789732898684536[138] = 0.0;
   out_4688789732898684536[139] = 0.0;
   out_4688789732898684536[140] = 0.0;
   out_4688789732898684536[141] = 0.0;
   out_4688789732898684536[142] = 0.0;
   out_4688789732898684536[143] = 0.0;
   out_4688789732898684536[144] = 0.0;
   out_4688789732898684536[145] = 0.0;
   out_4688789732898684536[146] = 0.0;
   out_4688789732898684536[147] = 0.0;
   out_4688789732898684536[148] = 0.0;
   out_4688789732898684536[149] = 0.0;
   out_4688789732898684536[150] = 0.0;
   out_4688789732898684536[151] = 0.0;
   out_4688789732898684536[152] = 1.0;
   out_4688789732898684536[153] = 0.0;
   out_4688789732898684536[154] = 0.0;
   out_4688789732898684536[155] = 0.0;
   out_4688789732898684536[156] = 0.0;
   out_4688789732898684536[157] = 0.0;
   out_4688789732898684536[158] = 0.0;
   out_4688789732898684536[159] = 0.0;
   out_4688789732898684536[160] = 0.0;
   out_4688789732898684536[161] = 0.0;
   out_4688789732898684536[162] = 0.0;
   out_4688789732898684536[163] = 0.0;
   out_4688789732898684536[164] = 0.0;
   out_4688789732898684536[165] = 0.0;
   out_4688789732898684536[166] = 0.0;
   out_4688789732898684536[167] = 0.0;
   out_4688789732898684536[168] = 0.0;
   out_4688789732898684536[169] = 0.0;
   out_4688789732898684536[170] = 0.0;
   out_4688789732898684536[171] = 1.0;
   out_4688789732898684536[172] = 0.0;
   out_4688789732898684536[173] = 0.0;
   out_4688789732898684536[174] = 0.0;
   out_4688789732898684536[175] = 0.0;
   out_4688789732898684536[176] = 0.0;
   out_4688789732898684536[177] = 0.0;
   out_4688789732898684536[178] = 0.0;
   out_4688789732898684536[179] = 0.0;
   out_4688789732898684536[180] = 0.0;
   out_4688789732898684536[181] = 0.0;
   out_4688789732898684536[182] = 0.0;
   out_4688789732898684536[183] = 0.0;
   out_4688789732898684536[184] = 0.0;
   out_4688789732898684536[185] = 0.0;
   out_4688789732898684536[186] = 0.0;
   out_4688789732898684536[187] = 0.0;
   out_4688789732898684536[188] = 0.0;
   out_4688789732898684536[189] = 0.0;
   out_4688789732898684536[190] = 1.0;
   out_4688789732898684536[191] = 0.0;
   out_4688789732898684536[192] = 0.0;
   out_4688789732898684536[193] = 0.0;
   out_4688789732898684536[194] = 0.0;
   out_4688789732898684536[195] = 0.0;
   out_4688789732898684536[196] = 0.0;
   out_4688789732898684536[197] = 0.0;
   out_4688789732898684536[198] = 0.0;
   out_4688789732898684536[199] = 0.0;
   out_4688789732898684536[200] = 0.0;
   out_4688789732898684536[201] = 0.0;
   out_4688789732898684536[202] = 0.0;
   out_4688789732898684536[203] = 0.0;
   out_4688789732898684536[204] = 0.0;
   out_4688789732898684536[205] = 0.0;
   out_4688789732898684536[206] = 0.0;
   out_4688789732898684536[207] = 0.0;
   out_4688789732898684536[208] = 0.0;
   out_4688789732898684536[209] = 1.0;
   out_4688789732898684536[210] = 0.0;
   out_4688789732898684536[211] = 0.0;
   out_4688789732898684536[212] = 0.0;
   out_4688789732898684536[213] = 0.0;
   out_4688789732898684536[214] = 0.0;
   out_4688789732898684536[215] = 0.0;
   out_4688789732898684536[216] = 0.0;
   out_4688789732898684536[217] = 0.0;
   out_4688789732898684536[218] = 0.0;
   out_4688789732898684536[219] = 0.0;
   out_4688789732898684536[220] = 0.0;
   out_4688789732898684536[221] = 0.0;
   out_4688789732898684536[222] = 0.0;
   out_4688789732898684536[223] = 0.0;
   out_4688789732898684536[224] = 0.0;
   out_4688789732898684536[225] = 0.0;
   out_4688789732898684536[226] = 0.0;
   out_4688789732898684536[227] = 0.0;
   out_4688789732898684536[228] = 1.0;
   out_4688789732898684536[229] = 0.0;
   out_4688789732898684536[230] = 0.0;
   out_4688789732898684536[231] = 0.0;
   out_4688789732898684536[232] = 0.0;
   out_4688789732898684536[233] = 0.0;
   out_4688789732898684536[234] = 0.0;
   out_4688789732898684536[235] = 0.0;
   out_4688789732898684536[236] = 0.0;
   out_4688789732898684536[237] = 0.0;
   out_4688789732898684536[238] = 0.0;
   out_4688789732898684536[239] = 0.0;
   out_4688789732898684536[240] = 0.0;
   out_4688789732898684536[241] = 0.0;
   out_4688789732898684536[242] = 0.0;
   out_4688789732898684536[243] = 0.0;
   out_4688789732898684536[244] = 0.0;
   out_4688789732898684536[245] = 0.0;
   out_4688789732898684536[246] = 0.0;
   out_4688789732898684536[247] = 1.0;
   out_4688789732898684536[248] = 0.0;
   out_4688789732898684536[249] = 0.0;
   out_4688789732898684536[250] = 0.0;
   out_4688789732898684536[251] = 0.0;
   out_4688789732898684536[252] = 0.0;
   out_4688789732898684536[253] = 0.0;
   out_4688789732898684536[254] = 0.0;
   out_4688789732898684536[255] = 0.0;
   out_4688789732898684536[256] = 0.0;
   out_4688789732898684536[257] = 0.0;
   out_4688789732898684536[258] = 0.0;
   out_4688789732898684536[259] = 0.0;
   out_4688789732898684536[260] = 0.0;
   out_4688789732898684536[261] = 0.0;
   out_4688789732898684536[262] = 0.0;
   out_4688789732898684536[263] = 0.0;
   out_4688789732898684536[264] = 0.0;
   out_4688789732898684536[265] = 0.0;
   out_4688789732898684536[266] = 1.0;
   out_4688789732898684536[267] = 0.0;
   out_4688789732898684536[268] = 0.0;
   out_4688789732898684536[269] = 0.0;
   out_4688789732898684536[270] = 0.0;
   out_4688789732898684536[271] = 0.0;
   out_4688789732898684536[272] = 0.0;
   out_4688789732898684536[273] = 0.0;
   out_4688789732898684536[274] = 0.0;
   out_4688789732898684536[275] = 0.0;
   out_4688789732898684536[276] = 0.0;
   out_4688789732898684536[277] = 0.0;
   out_4688789732898684536[278] = 0.0;
   out_4688789732898684536[279] = 0.0;
   out_4688789732898684536[280] = 0.0;
   out_4688789732898684536[281] = 0.0;
   out_4688789732898684536[282] = 0.0;
   out_4688789732898684536[283] = 0.0;
   out_4688789732898684536[284] = 0.0;
   out_4688789732898684536[285] = 1.0;
   out_4688789732898684536[286] = 0.0;
   out_4688789732898684536[287] = 0.0;
   out_4688789732898684536[288] = 0.0;
   out_4688789732898684536[289] = 0.0;
   out_4688789732898684536[290] = 0.0;
   out_4688789732898684536[291] = 0.0;
   out_4688789732898684536[292] = 0.0;
   out_4688789732898684536[293] = 0.0;
   out_4688789732898684536[294] = 0.0;
   out_4688789732898684536[295] = 0.0;
   out_4688789732898684536[296] = 0.0;
   out_4688789732898684536[297] = 0.0;
   out_4688789732898684536[298] = 0.0;
   out_4688789732898684536[299] = 0.0;
   out_4688789732898684536[300] = 0.0;
   out_4688789732898684536[301] = 0.0;
   out_4688789732898684536[302] = 0.0;
   out_4688789732898684536[303] = 0.0;
   out_4688789732898684536[304] = 1.0;
   out_4688789732898684536[305] = 0.0;
   out_4688789732898684536[306] = 0.0;
   out_4688789732898684536[307] = 0.0;
   out_4688789732898684536[308] = 0.0;
   out_4688789732898684536[309] = 0.0;
   out_4688789732898684536[310] = 0.0;
   out_4688789732898684536[311] = 0.0;
   out_4688789732898684536[312] = 0.0;
   out_4688789732898684536[313] = 0.0;
   out_4688789732898684536[314] = 0.0;
   out_4688789732898684536[315] = 0.0;
   out_4688789732898684536[316] = 0.0;
   out_4688789732898684536[317] = 0.0;
   out_4688789732898684536[318] = 0.0;
   out_4688789732898684536[319] = 0.0;
   out_4688789732898684536[320] = 0.0;
   out_4688789732898684536[321] = 0.0;
   out_4688789732898684536[322] = 0.0;
   out_4688789732898684536[323] = 1.0;
}
void f_fun(double *state, double dt, double *out_5484149369298258411) {
   out_5484149369298258411[0] = atan2((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), -(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]));
   out_5484149369298258411[1] = asin(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]));
   out_5484149369298258411[2] = atan2(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), -(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]));
   out_5484149369298258411[3] = dt*state[12] + state[3];
   out_5484149369298258411[4] = dt*state[13] + state[4];
   out_5484149369298258411[5] = dt*state[14] + state[5];
   out_5484149369298258411[6] = state[6];
   out_5484149369298258411[7] = state[7];
   out_5484149369298258411[8] = state[8];
   out_5484149369298258411[9] = state[9];
   out_5484149369298258411[10] = state[10];
   out_5484149369298258411[11] = state[11];
   out_5484149369298258411[12] = state[12];
   out_5484149369298258411[13] = state[13];
   out_5484149369298258411[14] = state[14];
   out_5484149369298258411[15] = state[15];
   out_5484149369298258411[16] = state[16];
   out_5484149369298258411[17] = state[17];
}
void F_fun(double *state, double dt, double *out_8872808891493047504) {
   out_8872808891493047504[0] = ((-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*cos(state[0])*cos(state[1]) - sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*cos(state[0])*cos(state[1]) - sin(dt*state[6])*sin(state[0])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_8872808891493047504[1] = ((-sin(dt*state[6])*sin(dt*state[8]) - sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*cos(state[1]) - (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*sin(state[1]) - sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(state[0]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*sin(state[1]) + (-sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) + sin(dt*state[8])*cos(dt*state[6]))*cos(state[1]) - sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(state[0]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_8872808891493047504[2] = 0;
   out_8872808891493047504[3] = 0;
   out_8872808891493047504[4] = 0;
   out_8872808891493047504[5] = 0;
   out_8872808891493047504[6] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(dt*cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) - dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_8872808891493047504[7] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*sin(dt*state[7])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[6])*sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) - dt*sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[7])*cos(dt*state[6])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[8])*sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]) - dt*sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_8872808891493047504[8] = ((dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((dt*sin(dt*state[6])*sin(dt*state[8]) + dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_8872808891493047504[9] = 0;
   out_8872808891493047504[10] = 0;
   out_8872808891493047504[11] = 0;
   out_8872808891493047504[12] = 0;
   out_8872808891493047504[13] = 0;
   out_8872808891493047504[14] = 0;
   out_8872808891493047504[15] = 0;
   out_8872808891493047504[16] = 0;
   out_8872808891493047504[17] = 0;
   out_8872808891493047504[18] = (-sin(dt*state[7])*sin(state[0])*cos(state[1]) - sin(dt*state[8])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_8872808891493047504[19] = (-sin(dt*state[7])*sin(state[1])*cos(state[0]) + sin(dt*state[8])*sin(state[0])*sin(state[1])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_8872808891493047504[20] = 0;
   out_8872808891493047504[21] = 0;
   out_8872808891493047504[22] = 0;
   out_8872808891493047504[23] = 0;
   out_8872808891493047504[24] = 0;
   out_8872808891493047504[25] = (dt*sin(dt*state[7])*sin(dt*state[8])*sin(state[0])*cos(state[1]) - dt*sin(dt*state[7])*sin(state[1])*cos(dt*state[8]) + dt*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_8872808891493047504[26] = (-dt*sin(dt*state[8])*sin(state[1])*cos(dt*state[7]) - dt*sin(state[0])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_8872808891493047504[27] = 0;
   out_8872808891493047504[28] = 0;
   out_8872808891493047504[29] = 0;
   out_8872808891493047504[30] = 0;
   out_8872808891493047504[31] = 0;
   out_8872808891493047504[32] = 0;
   out_8872808891493047504[33] = 0;
   out_8872808891493047504[34] = 0;
   out_8872808891493047504[35] = 0;
   out_8872808891493047504[36] = ((sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_8872808891493047504[37] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-sin(dt*state[7])*sin(state[2])*cos(state[0])*cos(state[1]) + sin(dt*state[8])*sin(state[0])*sin(state[2])*cos(dt*state[7])*cos(state[1]) - sin(state[1])*sin(state[2])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(-sin(dt*state[7])*cos(state[0])*cos(state[1])*cos(state[2]) + sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1])*cos(state[2]) - sin(state[1])*cos(dt*state[7])*cos(dt*state[8])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_8872808891493047504[38] = ((-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (-sin(state[0])*sin(state[1])*sin(state[2]) - cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_8872808891493047504[39] = 0;
   out_8872808891493047504[40] = 0;
   out_8872808891493047504[41] = 0;
   out_8872808891493047504[42] = 0;
   out_8872808891493047504[43] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(dt*(sin(state[0])*cos(state[2]) - sin(state[1])*sin(state[2])*cos(state[0]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*sin(state[2])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(dt*(-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_8872808891493047504[44] = (dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*sin(state[2])*cos(dt*state[7])*cos(state[1]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + (dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[7])*cos(state[1])*cos(state[2]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_8872808891493047504[45] = 0;
   out_8872808891493047504[46] = 0;
   out_8872808891493047504[47] = 0;
   out_8872808891493047504[48] = 0;
   out_8872808891493047504[49] = 0;
   out_8872808891493047504[50] = 0;
   out_8872808891493047504[51] = 0;
   out_8872808891493047504[52] = 0;
   out_8872808891493047504[53] = 0;
   out_8872808891493047504[54] = 0;
   out_8872808891493047504[55] = 0;
   out_8872808891493047504[56] = 0;
   out_8872808891493047504[57] = 1;
   out_8872808891493047504[58] = 0;
   out_8872808891493047504[59] = 0;
   out_8872808891493047504[60] = 0;
   out_8872808891493047504[61] = 0;
   out_8872808891493047504[62] = 0;
   out_8872808891493047504[63] = 0;
   out_8872808891493047504[64] = 0;
   out_8872808891493047504[65] = 0;
   out_8872808891493047504[66] = dt;
   out_8872808891493047504[67] = 0;
   out_8872808891493047504[68] = 0;
   out_8872808891493047504[69] = 0;
   out_8872808891493047504[70] = 0;
   out_8872808891493047504[71] = 0;
   out_8872808891493047504[72] = 0;
   out_8872808891493047504[73] = 0;
   out_8872808891493047504[74] = 0;
   out_8872808891493047504[75] = 0;
   out_8872808891493047504[76] = 1;
   out_8872808891493047504[77] = 0;
   out_8872808891493047504[78] = 0;
   out_8872808891493047504[79] = 0;
   out_8872808891493047504[80] = 0;
   out_8872808891493047504[81] = 0;
   out_8872808891493047504[82] = 0;
   out_8872808891493047504[83] = 0;
   out_8872808891493047504[84] = 0;
   out_8872808891493047504[85] = dt;
   out_8872808891493047504[86] = 0;
   out_8872808891493047504[87] = 0;
   out_8872808891493047504[88] = 0;
   out_8872808891493047504[89] = 0;
   out_8872808891493047504[90] = 0;
   out_8872808891493047504[91] = 0;
   out_8872808891493047504[92] = 0;
   out_8872808891493047504[93] = 0;
   out_8872808891493047504[94] = 0;
   out_8872808891493047504[95] = 1;
   out_8872808891493047504[96] = 0;
   out_8872808891493047504[97] = 0;
   out_8872808891493047504[98] = 0;
   out_8872808891493047504[99] = 0;
   out_8872808891493047504[100] = 0;
   out_8872808891493047504[101] = 0;
   out_8872808891493047504[102] = 0;
   out_8872808891493047504[103] = 0;
   out_8872808891493047504[104] = dt;
   out_8872808891493047504[105] = 0;
   out_8872808891493047504[106] = 0;
   out_8872808891493047504[107] = 0;
   out_8872808891493047504[108] = 0;
   out_8872808891493047504[109] = 0;
   out_8872808891493047504[110] = 0;
   out_8872808891493047504[111] = 0;
   out_8872808891493047504[112] = 0;
   out_8872808891493047504[113] = 0;
   out_8872808891493047504[114] = 1;
   out_8872808891493047504[115] = 0;
   out_8872808891493047504[116] = 0;
   out_8872808891493047504[117] = 0;
   out_8872808891493047504[118] = 0;
   out_8872808891493047504[119] = 0;
   out_8872808891493047504[120] = 0;
   out_8872808891493047504[121] = 0;
   out_8872808891493047504[122] = 0;
   out_8872808891493047504[123] = 0;
   out_8872808891493047504[124] = 0;
   out_8872808891493047504[125] = 0;
   out_8872808891493047504[126] = 0;
   out_8872808891493047504[127] = 0;
   out_8872808891493047504[128] = 0;
   out_8872808891493047504[129] = 0;
   out_8872808891493047504[130] = 0;
   out_8872808891493047504[131] = 0;
   out_8872808891493047504[132] = 0;
   out_8872808891493047504[133] = 1;
   out_8872808891493047504[134] = 0;
   out_8872808891493047504[135] = 0;
   out_8872808891493047504[136] = 0;
   out_8872808891493047504[137] = 0;
   out_8872808891493047504[138] = 0;
   out_8872808891493047504[139] = 0;
   out_8872808891493047504[140] = 0;
   out_8872808891493047504[141] = 0;
   out_8872808891493047504[142] = 0;
   out_8872808891493047504[143] = 0;
   out_8872808891493047504[144] = 0;
   out_8872808891493047504[145] = 0;
   out_8872808891493047504[146] = 0;
   out_8872808891493047504[147] = 0;
   out_8872808891493047504[148] = 0;
   out_8872808891493047504[149] = 0;
   out_8872808891493047504[150] = 0;
   out_8872808891493047504[151] = 0;
   out_8872808891493047504[152] = 1;
   out_8872808891493047504[153] = 0;
   out_8872808891493047504[154] = 0;
   out_8872808891493047504[155] = 0;
   out_8872808891493047504[156] = 0;
   out_8872808891493047504[157] = 0;
   out_8872808891493047504[158] = 0;
   out_8872808891493047504[159] = 0;
   out_8872808891493047504[160] = 0;
   out_8872808891493047504[161] = 0;
   out_8872808891493047504[162] = 0;
   out_8872808891493047504[163] = 0;
   out_8872808891493047504[164] = 0;
   out_8872808891493047504[165] = 0;
   out_8872808891493047504[166] = 0;
   out_8872808891493047504[167] = 0;
   out_8872808891493047504[168] = 0;
   out_8872808891493047504[169] = 0;
   out_8872808891493047504[170] = 0;
   out_8872808891493047504[171] = 1;
   out_8872808891493047504[172] = 0;
   out_8872808891493047504[173] = 0;
   out_8872808891493047504[174] = 0;
   out_8872808891493047504[175] = 0;
   out_8872808891493047504[176] = 0;
   out_8872808891493047504[177] = 0;
   out_8872808891493047504[178] = 0;
   out_8872808891493047504[179] = 0;
   out_8872808891493047504[180] = 0;
   out_8872808891493047504[181] = 0;
   out_8872808891493047504[182] = 0;
   out_8872808891493047504[183] = 0;
   out_8872808891493047504[184] = 0;
   out_8872808891493047504[185] = 0;
   out_8872808891493047504[186] = 0;
   out_8872808891493047504[187] = 0;
   out_8872808891493047504[188] = 0;
   out_8872808891493047504[189] = 0;
   out_8872808891493047504[190] = 1;
   out_8872808891493047504[191] = 0;
   out_8872808891493047504[192] = 0;
   out_8872808891493047504[193] = 0;
   out_8872808891493047504[194] = 0;
   out_8872808891493047504[195] = 0;
   out_8872808891493047504[196] = 0;
   out_8872808891493047504[197] = 0;
   out_8872808891493047504[198] = 0;
   out_8872808891493047504[199] = 0;
   out_8872808891493047504[200] = 0;
   out_8872808891493047504[201] = 0;
   out_8872808891493047504[202] = 0;
   out_8872808891493047504[203] = 0;
   out_8872808891493047504[204] = 0;
   out_8872808891493047504[205] = 0;
   out_8872808891493047504[206] = 0;
   out_8872808891493047504[207] = 0;
   out_8872808891493047504[208] = 0;
   out_8872808891493047504[209] = 1;
   out_8872808891493047504[210] = 0;
   out_8872808891493047504[211] = 0;
   out_8872808891493047504[212] = 0;
   out_8872808891493047504[213] = 0;
   out_8872808891493047504[214] = 0;
   out_8872808891493047504[215] = 0;
   out_8872808891493047504[216] = 0;
   out_8872808891493047504[217] = 0;
   out_8872808891493047504[218] = 0;
   out_8872808891493047504[219] = 0;
   out_8872808891493047504[220] = 0;
   out_8872808891493047504[221] = 0;
   out_8872808891493047504[222] = 0;
   out_8872808891493047504[223] = 0;
   out_8872808891493047504[224] = 0;
   out_8872808891493047504[225] = 0;
   out_8872808891493047504[226] = 0;
   out_8872808891493047504[227] = 0;
   out_8872808891493047504[228] = 1;
   out_8872808891493047504[229] = 0;
   out_8872808891493047504[230] = 0;
   out_8872808891493047504[231] = 0;
   out_8872808891493047504[232] = 0;
   out_8872808891493047504[233] = 0;
   out_8872808891493047504[234] = 0;
   out_8872808891493047504[235] = 0;
   out_8872808891493047504[236] = 0;
   out_8872808891493047504[237] = 0;
   out_8872808891493047504[238] = 0;
   out_8872808891493047504[239] = 0;
   out_8872808891493047504[240] = 0;
   out_8872808891493047504[241] = 0;
   out_8872808891493047504[242] = 0;
   out_8872808891493047504[243] = 0;
   out_8872808891493047504[244] = 0;
   out_8872808891493047504[245] = 0;
   out_8872808891493047504[246] = 0;
   out_8872808891493047504[247] = 1;
   out_8872808891493047504[248] = 0;
   out_8872808891493047504[249] = 0;
   out_8872808891493047504[250] = 0;
   out_8872808891493047504[251] = 0;
   out_8872808891493047504[252] = 0;
   out_8872808891493047504[253] = 0;
   out_8872808891493047504[254] = 0;
   out_8872808891493047504[255] = 0;
   out_8872808891493047504[256] = 0;
   out_8872808891493047504[257] = 0;
   out_8872808891493047504[258] = 0;
   out_8872808891493047504[259] = 0;
   out_8872808891493047504[260] = 0;
   out_8872808891493047504[261] = 0;
   out_8872808891493047504[262] = 0;
   out_8872808891493047504[263] = 0;
   out_8872808891493047504[264] = 0;
   out_8872808891493047504[265] = 0;
   out_8872808891493047504[266] = 1;
   out_8872808891493047504[267] = 0;
   out_8872808891493047504[268] = 0;
   out_8872808891493047504[269] = 0;
   out_8872808891493047504[270] = 0;
   out_8872808891493047504[271] = 0;
   out_8872808891493047504[272] = 0;
   out_8872808891493047504[273] = 0;
   out_8872808891493047504[274] = 0;
   out_8872808891493047504[275] = 0;
   out_8872808891493047504[276] = 0;
   out_8872808891493047504[277] = 0;
   out_8872808891493047504[278] = 0;
   out_8872808891493047504[279] = 0;
   out_8872808891493047504[280] = 0;
   out_8872808891493047504[281] = 0;
   out_8872808891493047504[282] = 0;
   out_8872808891493047504[283] = 0;
   out_8872808891493047504[284] = 0;
   out_8872808891493047504[285] = 1;
   out_8872808891493047504[286] = 0;
   out_8872808891493047504[287] = 0;
   out_8872808891493047504[288] = 0;
   out_8872808891493047504[289] = 0;
   out_8872808891493047504[290] = 0;
   out_8872808891493047504[291] = 0;
   out_8872808891493047504[292] = 0;
   out_8872808891493047504[293] = 0;
   out_8872808891493047504[294] = 0;
   out_8872808891493047504[295] = 0;
   out_8872808891493047504[296] = 0;
   out_8872808891493047504[297] = 0;
   out_8872808891493047504[298] = 0;
   out_8872808891493047504[299] = 0;
   out_8872808891493047504[300] = 0;
   out_8872808891493047504[301] = 0;
   out_8872808891493047504[302] = 0;
   out_8872808891493047504[303] = 0;
   out_8872808891493047504[304] = 1;
   out_8872808891493047504[305] = 0;
   out_8872808891493047504[306] = 0;
   out_8872808891493047504[307] = 0;
   out_8872808891493047504[308] = 0;
   out_8872808891493047504[309] = 0;
   out_8872808891493047504[310] = 0;
   out_8872808891493047504[311] = 0;
   out_8872808891493047504[312] = 0;
   out_8872808891493047504[313] = 0;
   out_8872808891493047504[314] = 0;
   out_8872808891493047504[315] = 0;
   out_8872808891493047504[316] = 0;
   out_8872808891493047504[317] = 0;
   out_8872808891493047504[318] = 0;
   out_8872808891493047504[319] = 0;
   out_8872808891493047504[320] = 0;
   out_8872808891493047504[321] = 0;
   out_8872808891493047504[322] = 0;
   out_8872808891493047504[323] = 1;
}
void h_4(double *state, double *unused, double *out_4259153792025137525) {
   out_4259153792025137525[0] = state[6] + state[9];
   out_4259153792025137525[1] = state[7] + state[10];
   out_4259153792025137525[2] = state[8] + state[11];
}
void H_4(double *state, double *unused, double *out_3511515151074540231) {
   out_3511515151074540231[0] = 0;
   out_3511515151074540231[1] = 0;
   out_3511515151074540231[2] = 0;
   out_3511515151074540231[3] = 0;
   out_3511515151074540231[4] = 0;
   out_3511515151074540231[5] = 0;
   out_3511515151074540231[6] = 1;
   out_3511515151074540231[7] = 0;
   out_3511515151074540231[8] = 0;
   out_3511515151074540231[9] = 1;
   out_3511515151074540231[10] = 0;
   out_3511515151074540231[11] = 0;
   out_3511515151074540231[12] = 0;
   out_3511515151074540231[13] = 0;
   out_3511515151074540231[14] = 0;
   out_3511515151074540231[15] = 0;
   out_3511515151074540231[16] = 0;
   out_3511515151074540231[17] = 0;
   out_3511515151074540231[18] = 0;
   out_3511515151074540231[19] = 0;
   out_3511515151074540231[20] = 0;
   out_3511515151074540231[21] = 0;
   out_3511515151074540231[22] = 0;
   out_3511515151074540231[23] = 0;
   out_3511515151074540231[24] = 0;
   out_3511515151074540231[25] = 1;
   out_3511515151074540231[26] = 0;
   out_3511515151074540231[27] = 0;
   out_3511515151074540231[28] = 1;
   out_3511515151074540231[29] = 0;
   out_3511515151074540231[30] = 0;
   out_3511515151074540231[31] = 0;
   out_3511515151074540231[32] = 0;
   out_3511515151074540231[33] = 0;
   out_3511515151074540231[34] = 0;
   out_3511515151074540231[35] = 0;
   out_3511515151074540231[36] = 0;
   out_3511515151074540231[37] = 0;
   out_3511515151074540231[38] = 0;
   out_3511515151074540231[39] = 0;
   out_3511515151074540231[40] = 0;
   out_3511515151074540231[41] = 0;
   out_3511515151074540231[42] = 0;
   out_3511515151074540231[43] = 0;
   out_3511515151074540231[44] = 1;
   out_3511515151074540231[45] = 0;
   out_3511515151074540231[46] = 0;
   out_3511515151074540231[47] = 1;
   out_3511515151074540231[48] = 0;
   out_3511515151074540231[49] = 0;
   out_3511515151074540231[50] = 0;
   out_3511515151074540231[51] = 0;
   out_3511515151074540231[52] = 0;
   out_3511515151074540231[53] = 0;
}
void h_10(double *state, double *unused, double *out_5361360575224554582) {
   out_5361360575224554582[0] = 9.8100000000000005*sin(state[1]) - state[4]*state[8] + state[5]*state[7] + state[12] + state[15];
   out_5361360575224554582[1] = -9.8100000000000005*sin(state[0])*cos(state[1]) + state[3]*state[8] - state[5]*state[6] + state[13] + state[16];
   out_5361360575224554582[2] = -9.8100000000000005*cos(state[0])*cos(state[1]) - state[3]*state[7] + state[4]*state[6] + state[14] + state[17];
}
void H_10(double *state, double *unused, double *out_1799876094351126338) {
   out_1799876094351126338[0] = 0;
   out_1799876094351126338[1] = 9.8100000000000005*cos(state[1]);
   out_1799876094351126338[2] = 0;
   out_1799876094351126338[3] = 0;
   out_1799876094351126338[4] = -state[8];
   out_1799876094351126338[5] = state[7];
   out_1799876094351126338[6] = 0;
   out_1799876094351126338[7] = state[5];
   out_1799876094351126338[8] = -state[4];
   out_1799876094351126338[9] = 0;
   out_1799876094351126338[10] = 0;
   out_1799876094351126338[11] = 0;
   out_1799876094351126338[12] = 1;
   out_1799876094351126338[13] = 0;
   out_1799876094351126338[14] = 0;
   out_1799876094351126338[15] = 1;
   out_1799876094351126338[16] = 0;
   out_1799876094351126338[17] = 0;
   out_1799876094351126338[18] = -9.8100000000000005*cos(state[0])*cos(state[1]);
   out_1799876094351126338[19] = 9.8100000000000005*sin(state[0])*sin(state[1]);
   out_1799876094351126338[20] = 0;
   out_1799876094351126338[21] = state[8];
   out_1799876094351126338[22] = 0;
   out_1799876094351126338[23] = -state[6];
   out_1799876094351126338[24] = -state[5];
   out_1799876094351126338[25] = 0;
   out_1799876094351126338[26] = state[3];
   out_1799876094351126338[27] = 0;
   out_1799876094351126338[28] = 0;
   out_1799876094351126338[29] = 0;
   out_1799876094351126338[30] = 0;
   out_1799876094351126338[31] = 1;
   out_1799876094351126338[32] = 0;
   out_1799876094351126338[33] = 0;
   out_1799876094351126338[34] = 1;
   out_1799876094351126338[35] = 0;
   out_1799876094351126338[36] = 9.8100000000000005*sin(state[0])*cos(state[1]);
   out_1799876094351126338[37] = 9.8100000000000005*sin(state[1])*cos(state[0]);
   out_1799876094351126338[38] = 0;
   out_1799876094351126338[39] = -state[7];
   out_1799876094351126338[40] = state[6];
   out_1799876094351126338[41] = 0;
   out_1799876094351126338[42] = state[4];
   out_1799876094351126338[43] = -state[3];
   out_1799876094351126338[44] = 0;
   out_1799876094351126338[45] = 0;
   out_1799876094351126338[46] = 0;
   out_1799876094351126338[47] = 0;
   out_1799876094351126338[48] = 0;
   out_1799876094351126338[49] = 0;
   out_1799876094351126338[50] = 1;
   out_1799876094351126338[51] = 0;
   out_1799876094351126338[52] = 0;
   out_1799876094351126338[53] = 1;
}
void h_13(double *state, double *unused, double *out_7293962001038002255) {
   out_7293962001038002255[0] = state[3];
   out_7293962001038002255[1] = state[4];
   out_7293962001038002255[2] = state[5];
}
void H_13(double *state, double *unused, double *out_7324597714318310456) {
   out_7324597714318310456[0] = 0;
   out_7324597714318310456[1] = 0;
   out_7324597714318310456[2] = 0;
   out_7324597714318310456[3] = 1;
   out_7324597714318310456[4] = 0;
   out_7324597714318310456[5] = 0;
   out_7324597714318310456[6] = 0;
   out_7324597714318310456[7] = 0;
   out_7324597714318310456[8] = 0;
   out_7324597714318310456[9] = 0;
   out_7324597714318310456[10] = 0;
   out_7324597714318310456[11] = 0;
   out_7324597714318310456[12] = 0;
   out_7324597714318310456[13] = 0;
   out_7324597714318310456[14] = 0;
   out_7324597714318310456[15] = 0;
   out_7324597714318310456[16] = 0;
   out_7324597714318310456[17] = 0;
   out_7324597714318310456[18] = 0;
   out_7324597714318310456[19] = 0;
   out_7324597714318310456[20] = 0;
   out_7324597714318310456[21] = 0;
   out_7324597714318310456[22] = 1;
   out_7324597714318310456[23] = 0;
   out_7324597714318310456[24] = 0;
   out_7324597714318310456[25] = 0;
   out_7324597714318310456[26] = 0;
   out_7324597714318310456[27] = 0;
   out_7324597714318310456[28] = 0;
   out_7324597714318310456[29] = 0;
   out_7324597714318310456[30] = 0;
   out_7324597714318310456[31] = 0;
   out_7324597714318310456[32] = 0;
   out_7324597714318310456[33] = 0;
   out_7324597714318310456[34] = 0;
   out_7324597714318310456[35] = 0;
   out_7324597714318310456[36] = 0;
   out_7324597714318310456[37] = 0;
   out_7324597714318310456[38] = 0;
   out_7324597714318310456[39] = 0;
   out_7324597714318310456[40] = 0;
   out_7324597714318310456[41] = 1;
   out_7324597714318310456[42] = 0;
   out_7324597714318310456[43] = 0;
   out_7324597714318310456[44] = 0;
   out_7324597714318310456[45] = 0;
   out_7324597714318310456[46] = 0;
   out_7324597714318310456[47] = 0;
   out_7324597714318310456[48] = 0;
   out_7324597714318310456[49] = 0;
   out_7324597714318310456[50] = 0;
   out_7324597714318310456[51] = 0;
   out_7324597714318310456[52] = 0;
   out_7324597714318310456[53] = 0;
}
void h_14(double *state, double *unused, double *out_2178582595346282582) {
   out_2178582595346282582[0] = state[6];
   out_2178582595346282582[1] = state[7];
   out_2178582595346282582[2] = state[8];
}
void H_14(double *state, double *unused, double *out_7474756007414024760) {
   out_7474756007414024760[0] = 0;
   out_7474756007414024760[1] = 0;
   out_7474756007414024760[2] = 0;
   out_7474756007414024760[3] = 0;
   out_7474756007414024760[4] = 0;
   out_7474756007414024760[5] = 0;
   out_7474756007414024760[6] = 1;
   out_7474756007414024760[7] = 0;
   out_7474756007414024760[8] = 0;
   out_7474756007414024760[9] = 0;
   out_7474756007414024760[10] = 0;
   out_7474756007414024760[11] = 0;
   out_7474756007414024760[12] = 0;
   out_7474756007414024760[13] = 0;
   out_7474756007414024760[14] = 0;
   out_7474756007414024760[15] = 0;
   out_7474756007414024760[16] = 0;
   out_7474756007414024760[17] = 0;
   out_7474756007414024760[18] = 0;
   out_7474756007414024760[19] = 0;
   out_7474756007414024760[20] = 0;
   out_7474756007414024760[21] = 0;
   out_7474756007414024760[22] = 0;
   out_7474756007414024760[23] = 0;
   out_7474756007414024760[24] = 0;
   out_7474756007414024760[25] = 1;
   out_7474756007414024760[26] = 0;
   out_7474756007414024760[27] = 0;
   out_7474756007414024760[28] = 0;
   out_7474756007414024760[29] = 0;
   out_7474756007414024760[30] = 0;
   out_7474756007414024760[31] = 0;
   out_7474756007414024760[32] = 0;
   out_7474756007414024760[33] = 0;
   out_7474756007414024760[34] = 0;
   out_7474756007414024760[35] = 0;
   out_7474756007414024760[36] = 0;
   out_7474756007414024760[37] = 0;
   out_7474756007414024760[38] = 0;
   out_7474756007414024760[39] = 0;
   out_7474756007414024760[40] = 0;
   out_7474756007414024760[41] = 0;
   out_7474756007414024760[42] = 0;
   out_7474756007414024760[43] = 0;
   out_7474756007414024760[44] = 1;
   out_7474756007414024760[45] = 0;
   out_7474756007414024760[46] = 0;
   out_7474756007414024760[47] = 0;
   out_7474756007414024760[48] = 0;
   out_7474756007414024760[49] = 0;
   out_7474756007414024760[50] = 0;
   out_7474756007414024760[51] = 0;
   out_7474756007414024760[52] = 0;
   out_7474756007414024760[53] = 0;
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
void pose_err_fun(double *nom_x, double *delta_x, double *out_3340371771934861605) {
  err_fun(nom_x, delta_x, out_3340371771934861605);
}
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_5330266366073462260) {
  inv_err_fun(nom_x, true_x, out_5330266366073462260);
}
void pose_H_mod_fun(double *state, double *out_4688789732898684536) {
  H_mod_fun(state, out_4688789732898684536);
}
void pose_f_fun(double *state, double dt, double *out_5484149369298258411) {
  f_fun(state,  dt, out_5484149369298258411);
}
void pose_F_fun(double *state, double dt, double *out_8872808891493047504) {
  F_fun(state,  dt, out_8872808891493047504);
}
void pose_h_4(double *state, double *unused, double *out_4259153792025137525) {
  h_4(state, unused, out_4259153792025137525);
}
void pose_H_4(double *state, double *unused, double *out_3511515151074540231) {
  H_4(state, unused, out_3511515151074540231);
}
void pose_h_10(double *state, double *unused, double *out_5361360575224554582) {
  h_10(state, unused, out_5361360575224554582);
}
void pose_H_10(double *state, double *unused, double *out_1799876094351126338) {
  H_10(state, unused, out_1799876094351126338);
}
void pose_h_13(double *state, double *unused, double *out_7293962001038002255) {
  h_13(state, unused, out_7293962001038002255);
}
void pose_H_13(double *state, double *unused, double *out_7324597714318310456) {
  H_13(state, unused, out_7324597714318310456);
}
void pose_h_14(double *state, double *unused, double *out_2178582595346282582) {
  h_14(state, unused, out_2178582595346282582);
}
void pose_H_14(double *state, double *unused, double *out_7474756007414024760) {
  H_14(state, unused, out_7474756007414024760);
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
